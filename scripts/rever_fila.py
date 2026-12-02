#!/usr/bin/env python3
"""
Revisor da Fila (corre no GitHub Actions, semanalmente ou à mão).

Avalia a qualidade de cada foto da Fila do Google Drive e grava ranking.json:
  - nota de 0 a 100 por foto (nitidez, resolução, exposição, contraste, cor);
  - nota por trabalho (média das fotos que ficam, com penalização pela pior);
  - fotos fracas a deixar de fora quando o trabalho tem fotos suficientes;
  - trabalhos abaixo da nota mínima ficam "reprovados" e não saem.
O ciclo diário passa a publicar primeiro os trabalhos com melhor nota.

O repositório é público: o ranking guarda só hashes, nunca nomes nem IDs do Drive.
"""
import base64
import io
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ciclo_diario import RAIZ, chave, listar_fila  # noqa: E402

RANKING = RAIZ / "ranking.json"
FOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
NOTA_FOTO_MIN = 38      # fotos abaixo disto saem do trabalho (se sobrarem pelo menos 3)
NOTA_TRABALHO_MIN = 45  # trabalhos abaixo disto não são publicados
MIN_FOTOS = 3
VISUAL_TOPO = 3                                   # os N primeiros da fila têm sempre revisão visual
VISUAL_MAX = int(os.environ.get("VISUAL_MAX", "20"))  # chamadas à IA por execução
PROMPT_VISUAL = (
    "És o revisor de conteúdo do Instagram da Tapetes Lavagens Automática (lavagem de tapetes, sofás, "
    "colchões, cadeiras, cortinas e estofos, no Kilamba, Luanda). Recebes uma folha com as fotos de UM "
    "serviço, que vão virar um Reel. Avalia se servem para mostrar a qualidade do trabalho a potenciais "
    "clientes. Valoriza: o artigo limpo bem visível e a ocupar a foto, antes/depois claro, boa luz, "
    "enquadramento direito, fundo arrumado, cores vivas. Penaliza: artigo pequeno ou cortado, fotos "
    "repetidas, sujidade ainda visível no resultado, fundo desarrumado, fotos escuras, tremidas ou de lado. "
    "Marca rejeitar=true se alguma foto mostrar o rosto de uma pessoa, documentos, ecrãs/capturas de ecrã, "
    "faturas, matrículas legíveis, ou se nenhuma foto mostrar um artigo têxtil limpo. "
    "Responde só em JSON: {\"nota\": inteiro 0-100, \"mostra_resultado\": true/false, "
    "\"rejeitar\": true/false, \"motivo\": \"frase curta em português, sem nomes de pessoas\"}."
)


def baixar_miniatura(fid, tentativas=3, tamanho=2000):
    """Miniatura do Drive (até 2000 px), já com a rotação EXIF aplicada pelo Google."""
    url = f"https://drive.google.com/thumbnail?id={fid}&sz=w{tamanho}"
    for i in range(tentativas):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                dados = r.read()
            im = Image.open(io.BytesIO(dados))
            return ImageOps.exif_transpose(im).convert("RGB")
        except Exception:
            time.sleep(2 * (i + 1))
    return None


def _laplaciano(g):
    return (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])


def _rampa(x, lo, hi):
    """0 em lo, 1 em hi (linear, limitado)."""
    return float(np.clip((x - lo) / (hi - lo), 0, 1))


def avaliar(im):
    """Devolve (nota 0-100, detalhes) para uma imagem PIL RGB."""
    w, h = im.size
    lado_maior = max(w, h)
    # análise numa escala fixa, para a nitidez ser comparável entre fotos
    escala = 900 / lado_maior
    peq = im.resize((max(1, round(w * escala)), max(1, round(h * escala))), Image.LANCZOS)
    a = np.asarray(peq, dtype=np.float32) / 255.0
    g = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)

    # nitidez: variância do laplaciano (média dos 3 blocos mais nítidos, para fundos lisos não penalizarem)
    lap = _laplaciano(g)
    bh, bw = max(1, lap.shape[0] // 4), max(1, lap.shape[1] // 4)
    blocos = sorted((float(lap[y:y + bh, x:x + bw].var())
                     for y in range(0, lap.shape[0] - bh + 1, bh)
                     for x in range(0, lap.shape[1] - bw + 1, bw)), reverse=True)
    nitidez = float(np.mean(blocos[:3])) * 1e4 if blocos else 0.0

    brilho = float(g.mean())
    contraste = float(g.std())
    queimado = float((g > 0.97).mean())
    escuro = float((g < 0.03).mean())
    rg, yb = a[..., 0] - a[..., 1], 0.5 * (a[..., 0] + a[..., 1]) - a[..., 2]
    cor = float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))

    s_nit = _rampa(np.log10(nitidez + 1), 0.6, 2.0)            # ~4 (desfocada) .. ~100 (nítida)
    s_res = _rampa(lado_maior, 480, 1500)                        # fotos do WhatsApp ~1600 px ficam bem
    s_exp = 1 - min(1.0, abs(brilho - 0.5) / 0.35)
    s_exp *= 1 - min(1.0, (queimado + escuro) * 2.5)
    s_con = _rampa(contraste, 0.08, 0.22)
    s_cor = _rampa(cor, 0.04, 0.20)

    nota = 100 * (0.34 * s_nit + 0.14 * s_res + 0.22 * s_exp + 0.18 * s_con + 0.12 * s_cor)
    if s_nit < 0.15:   # muito desfocada: não há composição que salve
        nota *= 0.6
    det = {"lado": lado_maior, "nitidez": round(nitidez, 1), "brilho": round(brilho, 2),
           "contraste": round(contraste, 3), "cor": round(cor, 3)}
    return round(nota, 1), det


def rever_trabalho(t, notas_fotos):
    fotos = [(fid, n) for fid, n in t["ficheiros"] if Path(n).suffix.lower() in FOTO_EXT]
    if not fotos:  # vídeos e trabalhos preparados à mão: confiança total
        return {"nota": 100.0, "fotos": 0, "excluir": [], "aprovado": True}
    notas = [(fid, notas_fotos.get(fid)) for fid, _ in fotos]
    validas = [(fid, n) for fid, n in notas if n is not None]
    if not validas:
        return {"nota": 0.0, "fotos": len(fotos), "excluir": [], "aprovado": False}
    validas.sort(key=lambda x: -x[1])
    ficam = [x for x in validas if x[1] >= NOTA_FOTO_MIN]
    if len(ficam) < MIN_FOTOS:
        ficam = validas[:MIN_FOTOS]
    excluir = [chave(fid) for fid, n in validas if (fid, n) not in ficam]
    excluir += [chave(fid) for fid, n in notas if n is None]
    valores = [n for _, n in ficam]
    nota = 0.75 * float(np.mean(valores)) + 0.25 * min(valores)
    if len(valores) < MIN_FOTOS:      # Reel curto demais
        nota -= 8
    return {"nota": round(nota, 1), "fotos": len(valores), "excluir": excluir,
            "aprovado": nota >= NOTA_TRABALHO_MIN}


def folha_contacto(fids, lado=512):
    """Junta as fotos de um trabalho numa só imagem (até 6, em grelha) e devolve um data URL JPEG."""
    imgs = [im for im in (baixar_miniatura(f, tamanho=900) for f in fids[:6]) if im is not None]
    if not imgs:
        return None
    cols = 2 if len(imgs) <= 4 else 3
    linhas = (len(imgs) + cols - 1) // cols
    folha = Image.new("RGB", (cols * lado, linhas * lado), (20, 20, 20))
    for i, im in enumerate(imgs):
        im = ImageOps.contain(im, (lado - 8, lado - 8))
        x = (i % cols) * lado + (lado - im.width) // 2
        y = (i // cols) * lado + (lado - im.height) // 2
        folha.paste(im, (x, y))
    buf = io.BytesIO()
    folha.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def avaliar_visual(t, excluir):
    fids = [fid for fid, n in t["ficheiros"]
            if Path(n).suffix.lower() in FOTO_EXT and chave(fid) not in excluir]
    imagem = folha_contacto(fids)
    if imagem is None:
        return None
    pedido = json.dumps({
        "model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "max_tokens": 300,
        "messages": [
            {"role": "system", "content": PROMPT_VISUAL},
            {"role": "user", "content": [
                {"type": "text", "text": f"Folha com {len(fids[:6])} fotos de um mesmo serviço."},
                {"type": "image_url", "image_url": {"url": imagem, "detail": "high"}}]}]})
    corpo = json.dumps({"segredo": os.environ["MAKE_SEGREDO"], "acao": "avaliar",
                        "pedido": pedido}).encode()
    req = urllib.request.Request(os.environ["MAKE_WEBHOOK"], data=corpo,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            res = json.loads(r.read().decode("utf-8", "replace"))
        if res.get("erro") or "nota" not in res:
            print(f"  revisão visual sem resposta válida: {res}")
            return None
        return {"nota": max(0, min(100, int(res["nota"]))),
                "rejeitar": bool(res.get("rejeitar")),
                "mostra_resultado": bool(res.get("mostra_resultado", True)),
                "motivo": str(res.get("motivo", ""))[:160]}
    except Exception as e:
        print(f"  revisão visual falhou: {e}")
        return None


def combinar(tec, vis):
    """Nota final = 40% técnica + 60% visual; a IA pode reprovar o trabalho."""
    r = dict(tec)
    if vis is None:
        return r
    r["tecnica"] = tec["nota"]
    r["visual"] = vis
    r["nota"] = round(0.4 * tec["nota"] + 0.6 * vis["nota"] - (0 if vis["mostra_resultado"] else 10), 1)
    r["aprovado"] = tec["aprovado"] and not vis["rejeitar"] and r["nota"] >= NOTA_TRABALHO_MIN
    return r


def revisao_visual(fila, tecnicos, cache_visual, publicados):
    """Garante revisão visual dos primeiros da fila (os próximos a sair)."""
    if not (os.environ.get("MAKE_WEBHOOK") and os.environ.get("MAKE_SEGREDO")):
        print("Revisão visual desligada (faltam MAKE_WEBHOOK/MAKE_SEGREDO).")
        return
    por_chave = {chave(t["nome"]): t for t in fila}
    chamadas = 0
    while chamadas < VISUAL_MAX:
        finais = {k: combinar(v, cache_visual.get(k)) for k, v in tecnicos.items()}
        topo = [k for k, v in sorted(finais.items(), key=lambda kv: -kv[1]["nota"])
                if v["aprovado"] and k not in publicados][:VISUAL_TOPO]
        falta = [k for k in topo if k not in cache_visual]
        if not falta:
            break
        k = falta[0]
        vis = avaliar_visual(por_chave[k], set(tecnicos[k]["excluir"]))
        chamadas += 1
        if vis is None:
            cache_visual[k] = {"nota": tecnicos[k]["nota"], "rejeitar": False,
                               "mostra_resultado": True, "motivo": "revisão visual indisponível"}
        else:
            cache_visual[k] = vis
        print(f"  IA: nota técnica {tecnicos[k]['nota']} -> visual {cache_visual[k]['nota']}"
              f"{' REJEITADO' if cache_visual[k]['rejeitar'] else ''} · {cache_visual[k]['motivo']}")
    print(f"Revisão visual: {chamadas} trabalhos avaliados pela IA nesta execução.")


def main():
    fila = listar_fila(os.environ["FILA_URL"])
    if not fila:
        print("Fila vazia ou inacessível; ranking não alterado.")
        return
    anterior = json.loads(RANKING.read_text()) if RANKING.exists() else {}
    cache = anterior.get("fotos", {})  # hash da foto -> nota (não volta a descarregar)

    pendentes = {fid for t in fila for fid, n in t["ficheiros"]
                 if Path(n).suffix.lower() in FOTO_EXT and chave(fid) not in cache}
    print(f"{len(fila)} trabalhos; {len(pendentes)} fotos novas para avaliar "
          f"({len(cache)} já avaliadas).")

    def tarefa(fid):
        im = baixar_miniatura(fid)
        return fid, (avaliar(im)[0] if im is not None else None)

    feitos = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for fid, nota in ex.map(tarefa, sorted(pendentes)):
            if nota is not None:
                cache[chave(fid)] = nota
            feitos += 1
            if feitos % 100 == 0:
                print(f"  {feitos}/{len(pendentes)} avaliadas")

    notas_fotos = {fid: cache.get(chave(fid)) for t in fila for fid, _ in t["ficheiros"]}
    tecnicos = {chave(t["nome"]): rever_trabalho(t, notas_fotos) for t in fila}
    cache_visual = {k: v for k, v in anterior.get("visual", {}).items()
                    if v.get("motivo") != "revisão visual indisponível"}  # volta a tentar estes
    reg = RAIZ / "publicados.json"
    publicados = set(json.loads(reg.read_text())["publicados"]) if reg.exists() else set()
    revisao_visual(fila, tecnicos, cache_visual, publicados)
    trabalhos = {k: combinar(v, cache_visual.get(k)) for k, v in tecnicos.items()}

    todas = sorted(cache.values())
    aprovados = sorted((v["nota"] for v in trabalhos.values() if v["aprovado"]), reverse=True)
    resumo = {
        "atualizado": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "trabalhos": len(trabalhos), "aprovados": len(aprovados),
        "reprovados": len(trabalhos) - len(aprovados),
        "fotos_avaliadas": len(todas),
        "fotos_excluidas": sum(len(v["excluir"]) for v in trabalhos.values()),
        "nota_media_foto": round(float(np.mean(todas)), 1) if todas else None,
        "top10_trabalhos": aprovados[:10],
        "revistos_pela_ia": len(cache_visual),
        "rejeitados_pela_ia": sum(1 for v in cache_visual.values() if v.get("rejeitar")),
    }
    RANKING.write_text(json.dumps({"resumo": resumo, "trabalhos": trabalhos, "fotos": cache,
                                   "visual": cache_visual},
                                  indent=1, sort_keys=True))
    print(json.dumps(resumo, indent=2, ensure_ascii=False))
    faixas = [(0, 30), (30, 45), (45, 60), (60, 75), (75, 101)]
    print("Distribuição das notas das fotos:")
    for lo, hi in faixas:
        print(f"  {lo:>3}-{min(hi, 100):<3}: {sum(lo <= n < hi for n in todas)}")


if __name__ == "__main__":
    main()
