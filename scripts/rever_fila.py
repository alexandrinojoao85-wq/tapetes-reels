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


def baixar_miniatura(fid, tentativas=3):
    """Miniatura do Drive (até 2000 px), já com a rotação EXIF aplicada pelo Google."""
    url = f"https://drive.google.com/thumbnail?id={fid}&sz=w2000"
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
    trabalhos = {chave(t["nome"]): rever_trabalho(t, notas_fotos) for t in fila}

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
    }
    RANKING.write_text(json.dumps({"resumo": resumo, "trabalhos": trabalhos, "fotos": cache},
                                  indent=1, sort_keys=True))
    print(json.dumps(resumo, indent=2, ensure_ascii=False))
    faixas = [(0, 30), (30, 45), (45, 60), (60, 75), (75, 101)]
    print("Distribuição das notas das fotos:")
    for lo, hi in faixas:
        print(f"  {lo:>3}-{min(hi, 100):<3}: {sum(lo <= n < hi for n in todas)}")


if __name__ == "__main__":
    main()
