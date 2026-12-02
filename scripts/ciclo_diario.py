#!/usr/bin/env python3
"""
Ciclo diário (corre no GitHub Actions):
  1. Lê a pasta pública "Reels Instagram/Fila" do Google Drive.
  2. Roda o tipo de vídeo: fotos reais → vídeo IA (Higgsfield) → animação, e repete.
     Fotos: o trabalho com melhor nota do revisor. IA: o próximo da fila no Make. Animação: guião pela IA.
     - Cada SUBPASTA da Fila é um trabalho (clipes antes*/depois*, gancho.txt, legenda.txt).
     - Um vídeo solto na raiz da Fila também é um trabalho (tratado como "pronto").
  3. Monta o Reel com scripts/editar_reel.py.
  4. Aloja o MP4 no ramo "media" deste repositório (link público, sem histórico acumulado).
  5. Chama o webhook do Make, que escreve a legenda, publica no Instagram e avisa no WhatsApp.
  6. Regista o trabalho em publicados.json para não repetir.

Variáveis de ambiente (segredos do repositório):
  FILA_URL       link da pasta Fila (partilhada "qualquer pessoa com o link")
  MAKE_WEBHOOK   URL do webhook do cenário de publicação
  MAKE_SEGREDO   segredo combinado com o filtro do cenário
Opcionais: GITHUB_REPOSITORY, GITHUB_TOKEN (fornecidos pelo Actions), SIMULAR=1 (não publica).
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
from pathlib import Path

import gdown

import conteudo

RAIZ = Path(__file__).resolve().parent.parent
REGISTO = RAIZ / "publicados.json"
EDITOR = RAIZ / "scripts/editar_reel.py"
CFG_ROT = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
MEDIA_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm",
             ".jpg", ".jpeg", ".png", ".webp", ".heic"}
TEXTO = {"gancho.txt", "legenda.txt"}


def chave(txt):
    # Guarda só um hash: os nomes das pastas podem ter nomes de clientes e o repositório é público.
    return hashlib.sha1(txt.encode("utf-8")).hexdigest()[:16]


def slug(txt):
    t = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()[:40] or "reel"


ENTRADA = re.compile(
    r'<a href="https://drive\.google\.com/(file/d|drive/folders)/([\w-]+)[^"]*"[^>]*>.*?'
    r'<div class="flip-entry-title">([^<]*)</div>', re.S)


def ler_pasta(pasta_id):
    """Lista uma pasta pública do Drive pela vista incorporada (sem o limite de 50 ficheiros)."""
    url = f"https://drive.google.com/embeddedfolderview?id={pasta_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        pagina = r.read().decode("utf-8", "replace")
    for tipo, fid, nome in ENTRADA.findall(pagina):
        yield ("pasta" if "folders" in tipo else "ficheiro"), fid, html.unescape(nome).strip()


class Item:
    def __init__(self, id, path):
        self.id, self.path = id, path


def listar_drive(url):
    m = re.search(r"folders/([\w-]+)", url) or re.search(r"[?&]id=([\w-]+)", url)
    if not m:
        raise SystemExit("FILA_URL não parece um link de pasta do Google Drive.")
    itens = []
    for tipo, fid, nome in ler_pasta(m.group(1)):
        if tipo == "ficheiro":
            itens.append(Item(fid, f"Fila/{nome}"))
        else:  # um nível de subpastas: cada uma é um trabalho ou um "Banco"
            for tipo2, fid2, nome2 in ler_pasta(fid):
                if tipo2 == "ficheiro":
                    itens.append(Item(fid2, f"Fila/{nome}/{nome2}"))
    return itens


def listar_fila(url):
    try:
        itens = listar_drive(url)
    except SystemExit:
        raise
    except Exception as e:  # pasta temporariamente inacessível
        print(f"Não foi possível listar a Fila: {e}")
        return []
    if not itens:
        return []
    raiz = Path(itens[0].path).parts[0]
    trabalhos, bancos = {}, {}
    for it in itens:
        partes = Path(it.path).parts
        rel = partes[1:] if partes and partes[0] == raiz else partes
        if not rel:
            continue
        nome_fich = rel[-1]
        if Path(nome_fich).suffix.lower() not in MEDIA_EXT and nome_fich.lower() not in TEXTO:
            continue
        if len(rel) == 1:  # vídeo solto na raiz da Fila
            if Path(nome_fich).suffix.lower() in MEDIA_EXT:
                trabalhos[nome_fich] = {"nome": Path(nome_fich).stem, "solto": True,
                                        "ficheiros": [(it.id, nome_fich)]}
        else:
            pasta = rel[0]
            if pasta.lower().startswith("banco"):
                bancos.setdefault(pasta, []).append((it.id, nome_fich))
                continue
            t = trabalhos.setdefault(pasta, {"nome": pasta, "solto": False, "ficheiros": []})
            t["ficheiros"].append((it.id, nome_fich))
    for pasta, ficheiros in bancos.items():
        for t in agrupar_banco(pasta, ficheiros):
            trabalhos[t["nome"]] = t
    return [trabalhos[k] for k in sorted(trabalhos)]


CARIMBO = re.compile(r"(\d{4})-(\d{2})-(\d{2})[-_ ]?(\d{2})[-.:]?(\d{2})[-.:]?(\d{2})")


def carimbo(nome):
    """Data/hora no nome do ficheiro (ex.: PHOTO-2025-05-26-17-40-30.jpg, IMG_20250526_174030.jpg)."""
    m = CARIMBO.search(nome.replace("_", "-"))
    if not m:
        return None
    try:
        return dt.datetime(*map(int, m.groups()))
    except ValueError:
        return None


def agrupar_banco(pasta, ficheiros, intervalo_min=20, maximo=6, minimo=3):
    """
    Pasta "Banco ..." = arquivo de fotos soltas. Fotos tiradas com poucos minutos de
    diferença pertencem ao mesmo serviço e ficam juntas (no máximo 6 fotos por Reel).
    Grupos com menos de 3 fotos juntam-se aos serviços seguintes, para o Reel ter duração decente.
    """
    vistos, itens = set(), []
    for fid, nome in ficheiros:
        if Path(nome).suffix.lower() not in MEDIA_EXT or nome in vistos:
            continue  # ignora .txt, .gif e duplicados com o mesmo nome
        vistos.add(nome)
        itens.append((carimbo(nome) or dt.datetime.max, nome, fid))
    itens.sort()
    grupos, atual = [], []
    for c, nome, fid in itens:
        if atual:
            anterior = atual[-1][0]
            mesmo = (c != dt.datetime.max and anterior != dt.datetime.max
                     and (c - anterior).total_seconds() <= intervalo_min * 60)
            if not mesmo or len(atual) >= maximo:
                grupos.append(atual)
                atual = []
        atual.append((c, nome, fid))
    if atual:
        grupos.append(atual)
    # junta grupos pequenos aos seguintes até ter pelo menos `minimo` fotos (sem passar de `maximo`)
    juntos = []
    for g in grupos:
        if juntos and len(juntos[-1]) < minimo and len(juntos[-1]) + len(g) <= maximo:
            juntos[-1].extend(g)
        else:
            juntos.append(list(g))
    trabalhos = []
    for g in juntos:
        inicio = g[0][0]
        marca = inicio.strftime("%Y-%m-%d %H%M") if inicio != dt.datetime.max else g[0][1]
        trabalhos.append({"nome": f"{pasta} {marca}", "solto": False, "banco": True,
                          "ficheiros": [(fid, f"{i:02d}_{nome}") for i, (_, nome, fid) in enumerate(g)]})
    return trabalhos


RANKING = RAIZ / "ranking.json"
FOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def priorizar(fila):
    """
    Ordena a fila pela nota do revisor (scripts/rever_fila.py): melhores primeiro.
    Trabalhos reprovados não saem; fotos fracas marcadas pelo revisor ficam de fora.
    Trabalhos ainda sem nota entram com nota neutra (50).
    Os já aprovados pela revisão visual (IA) passam à frente dos que só têm nota técnica.
    """
    if not RANKING.exists():
        return fila
    notas = json.loads(RANKING.read_text()).get("trabalhos", {})
    saida = []
    for t in fila:
        r = notas.get(chave(t["nome"]))
        if r is None:
            t["nota"] = 50.0
        elif not r["aprovado"]:
            continue
        else:
            t["nota"] = r["nota"]
            t["revisto_ia"] = "visual" in r
            fora = set(r.get("excluir", []))
            if fora:
                t["ficheiros"] = [(fid, n) for fid, n in t["ficheiros"] if chave(fid) not in fora]
        saida.append(t)
    # aprovados pela revisão visual da IA saem primeiro; depois os que só têm nota técnica
    saida.sort(key=lambda t: (not t.get("revisto_ia", False), -t["nota"]))
    return saida


def endireitar(caminho):
    """Aplica a rotação EXIF (fotos de telemóvel apareciam de lado no vídeo)."""
    if caminho.suffix.lower() not in FOTO_EXT:
        return
    try:
        from PIL import Image, ImageOps
        with Image.open(caminho) as im:
            orient = im.getexif().get(0x0112, 1)
            if orient == 1:
                return
            novo = ImageOps.exif_transpose(im).convert("RGB")
        novo.save(caminho, quality=95)
    except Exception as e:
        print(f"Aviso: não consegui endireitar {caminho.name}: {e}")


def git(*args, cwd=RAIZ):
    subprocess.run(["git", *args], cwd=cwd, check=True)


def alojar(video, repo, token):
    """Força o ramo 'media' a conter só o vídeo de hoje e devolve o link raw fixo ao commit."""
    # O ramo 'media' parte sempre do commit atual de main + 1 commit com o vídeo do dia.
    # É reescrito todos os dias (push --force), por isso os vídeos antigos não se acumulam.
    with tempfile.TemporaryDirectory() as tmp:
        arvore = Path(tmp) / "media"
        git("worktree", "add", "-q", "-B", "media", str(arvore), "HEAD")
        try:
            (arvore / "media").mkdir(exist_ok=True)
            shutil.copy(video, arvore / "media" / video.name)
            git("add", "-f", f"media/{video.name}", cwd=arvore)
            git("-c", "user.name=reels-bot", "-c", "user.email=reels-bot@users.noreply.github.com",
                "commit", "-q", "-m", f"Reel {video.name}", cwd=arvore)
            git("push", "-q", "--force", "origin", "media", cwd=arvore)
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=arvore, capture_output=True,
                                 text=True, check=True).stdout.strip()
        finally:
            git("worktree", "remove", "--force", str(arvore))
    return f"https://raw.githubusercontent.com/{repo}/{sha}/media/{video.name}"


def esperar_link(url, tentativas=20):
    for _ in range(tentativas):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200 and int(r.headers.get("Content-Length", "0")) > 100_000:
                    return
        except Exception:
            pass
        time.sleep(15)
    raise SystemExit(f"O link público não ficou disponível: {url}")


def chamar_make(payload):
    req = urllib.request.Request(os.environ["MAKE_WEBHOOK"], data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        corpo = r.read().decode("utf-8", "replace")
    print("Resposta do Make:", corpo)
    try:
        return json.loads(corpo).get("ok") is True
    except json.JSONDecodeError:
        return "ok" in corpo.lower() and "false" not in corpo.lower()


def preparar_fotos(fila, tmp):
    """Reel com as fotos reais do melhor trabalho da fila. Devolve dict ou None."""
    if not fila:
        return None
    trab = fila[0]
    print(f"Trabalho de fotos: {trab['nome']} ({len(trab['ficheiros'])} ficheiros, "
          f"nota {trab.get('nota', 's/ nota')}); ficam {len(fila) - 1} na fila.")
    entrada = tmp / "entrada"
    entrada.mkdir()
    for fid, nome in trab["ficheiros"]:
        destino = entrada / (f"pronto{Path(nome).suffix}" if trab["solto"] else nome)
        gdown.download(id=fid, output=str(destino), quiet=True)
        endireitar(destino)
    ler = lambda n: (entrada / n).read_text(encoding="utf-8").strip() if (entrada / n).exists() else ""
    video = tmp / f"{dt.date.today().isoformat()}_{slug(trab['nome'])}.mp4"
    subprocess.run([sys.executable, str(EDITOR), str(entrada), str(video)], check=True)
    descricao = ("Fotos de um serviço já realizado (lavagem de sofás, estofos, colchões, tapetes "
                 "ou cadeiras); o vídeo mostra o resultado final") if trab.get("banco") else trab["nome"]
    return {"video": video, "nome": descricao, "legenda": ler("legenda.txt"), "gancho": ler("gancho.txt"),
            "registo": chave(trab["nome"]), "tema": "fotos reais"}


def preparar_ia(tmp):
    """Reel com clipes gerados por IA (Higgsfield) da fila do Make. Devolve dict ou None."""
    dados = conteudo.proximo_ia()
    if not dados:
        return None
    print(f"Vídeo IA: estilo {dados.get('estilo')} · {dados.get('gancho')}")
    pasta = tmp / "clipes"
    pasta.mkdir()
    for i, url in enumerate(dados["clips"]):
        conteudo.descarregar(url, pasta / f"c{i:02d}.mp4")
    (tmp / "dados.json").write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    video = tmp / f"{dt.date.today().isoformat()}_ia-{slug(dados.get('estilo', ''))}.mp4"
    subprocess.run([sys.executable, str(RAIZ / "scripts/montar_ia.py"), str(tmp / "dados.json"),
                    str(pasta), str(video)], check=True)
    nome = (f"Vídeo ilustrativo criado com IA (estilo: {dados.get('estilo')}) sobre: {dados.get('tema', '')}. "
            "Não é um serviço real de cliente. No fim da legenda escreve: 'Imagens criadas com IA.'")
    return {"video": video, "nome": nome, "legenda": dados.get("legenda", ""),
            "gancho": dados.get("gancho", ""), "registo": None, "tema": dados.get("tema", "ia")}


def preparar_animacao(tmp, usados):
    """Reel animado (motion graphics) com guião escrito pela IA. Nunca falha por falta de material."""
    tema, guiao = conteudo.gerar_guiao(usados)
    print(f"Animação: {tema} ({guiao.get('formato')})")
    (tmp / "guiao.json").write_text(json.dumps(guiao, ensure_ascii=False), encoding="utf-8")
    video = tmp / f"{dt.date.today().isoformat()}_animacao-{slug(tema)}.mp4"
    subprocess.run([sys.executable, str(RAIZ / "scripts/animacao.py"), str(tmp / "guiao.json"),
                    str(video)], check=True)
    textos = " | ".join(c.get("texto") or c.get("titulo") or c.get("mito") or c.get("pergunta") or ""
                        for c in guiao["cenas"])
    return {"video": video, "nome": f"Vídeo animado com dicas da Tapetes sobre: {tema}. Conteúdo: {textos}",
            "legenda": guiao.get("notas_legenda", ""), "gancho": guiao.get("gancho", ""),
            "registo": None, "tema": tema}


def main():
    registo = json.loads(REGISTO.read_text()) if REGISTO.exists() else {"publicados": []}
    registo.setdefault("historico", [])
    feitos = set(registo["publicados"])
    rotacao = CFG_ROT.get("rotacao", ["fotos", "ia", "animacao"])
    if registo["historico"]:
        ultimo = registo["historico"][-1]["tipo"]
    else:  # antes da rotação só se publicavam fotos
        ultimo = "fotos" if registo["publicados"] else rotacao[-1]
    i = (rotacao.index(ultimo) + 1) % len(rotacao) if ultimo in rotacao else 0
    ordem = rotacao[i:] + rotacao[:i]
    if os.environ.get("TIPO") in rotacao:  # forçar um tipo (testes)
        ordem = [os.environ["TIPO"]] + [t for t in ordem if t != os.environ["TIPO"]]
    usados = [h.get("tema") for h in registo["historico"] if h.get("tipo") == "animacao"]

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        prop, tipo = None, None
        for tipo in ordem:
            print(f"Tipo de hoje: {tipo}")
            sub = tmp / tipo
            sub.mkdir()
            if tipo == "fotos":
                fila = [t for t in listar_fila(os.environ["FILA_URL"]) if chave(t["nome"]) not in feitos]
                prop = preparar_fotos(priorizar(fila), sub)
            elif tipo == "ia":
                prop = preparar_ia(sub)
            else:
                prop = preparar_animacao(sub, usados)
            if prop:
                break
            print(f"Sem material para '{tipo}'; passa ao tipo seguinte.")
        if not prop:
            print("Nada para publicar hoje.")
            return

        if os.environ.get("SIMULAR") == "1":
            out = RAIZ / "simulacao" / prop["video"].name
            out.parent.mkdir(exist_ok=True)
            shutil.copy(prop["video"], out)
            print(f"SIMULAÇÃO ({tipo}): vídeo guardado em {out}; nada publicado.")
            return

        url = alojar(prop["video"], os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
        print("Link público:", url)
        esperar_link(url)

    ok = chamar_make({"segredo": os.environ["MAKE_SEGREDO"], "nome": prop["nome"],
                      "video_url": url, "legenda": prop["legenda"], "gancho": prop["gancho"]})
    if not ok:
        raise SystemExit("O Make não confirmou a publicação (ver WhatsApp / histórico do Make).")

    if prop["registo"]:
        registo["publicados"].append(prop["registo"])
    registo["historico"].append({"data": dt.date.today().isoformat(), "tipo": tipo, "tema": prop["tema"]})
    registo["historico"] = registo["historico"][-200:]
    REGISTO.write_text(json.dumps(registo, indent=2, ensure_ascii=False))
    git("add", "publicados.json")
    git("-c", "user.name=reels-bot", "-c", "user.email=reels-bot@users.noreply.github.com",
        "commit", "-q", "-m", f"Proposto ({tipo}): reel de {dt.date.today().isoformat()}")
    git("push", "-q")
    print("Concluído.")


if __name__ == "__main__":
    main()
