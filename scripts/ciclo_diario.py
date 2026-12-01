#!/usr/bin/env python3
"""
Ciclo diário (corre no GitHub Actions):
  1. Lê a pasta pública "Reels Instagram/Fila" do Google Drive.
  2. Escolhe o próximo trabalho por publicar (ordem alfabética).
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

RAIZ = Path(__file__).resolve().parent.parent
REGISTO = RAIZ / "publicados.json"
EDITOR = RAIZ / "scripts/editar_reel.py"
MEDIA_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm",
             ".jpg", ".jpeg", ".png", ".webp", ".heic"}
TEXTO = {"gancho.txt", "legenda.txt"}


def chave(txt):
    # Guarda só um hash: os nomes das pastas podem ter nomes de clientes e o repositório é público.
    return hashlib.sha1(txt.encode("utf-8")).hexdigest()[:16]


def slug(txt):
    t = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()[:40] or "reel"


def listar_fila(url):
    try:
        itens = gdown.download_folder(url=url, skip_download=True, quiet=True, remaining_ok=True)
    except Exception as e:  # pasta vazia ou temporariamente inacessível
        print(f"Não foi possível listar a Fila: {e}")
        return []
    if not itens:
        return []
    raiz = Path(itens[0].path).parts[0]
    trabalhos = {}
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
            t = trabalhos.setdefault(pasta, {"nome": pasta, "solto": False, "ficheiros": []})
            t["ficheiros"].append((it.id, nome_fich))
    return [trabalhos[k] for k in sorted(trabalhos)]


def git(*args, cwd=RAIZ):
    subprocess.run(["git", *args], cwd=cwd, check=True)


def alojar(video, repo, token):
    """Força o ramo 'media' a conter só o vídeo de hoje e devolve o link raw fixo ao commit."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copy(video, tmp / video.name)
        git("init", "-q", "-b", "media", cwd=tmp)
        git("-c", "user.name=reels-bot", "-c", "user.email=reels-bot@users.noreply.github.com",
            "add", video.name, cwd=tmp)
        git("-c", "user.name=reels-bot", "-c", "user.email=reels-bot@users.noreply.github.com",
            "commit", "-q", "-m", f"Reel {video.name}", cwd=tmp)
        remoto = f"https://x-access-token:{token}@github.com/{repo}.git"
        git("push", "-q", "--force", remoto, "media", cwd=tmp)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp, capture_output=True,
                             text=True, check=True).stdout.strip()
    return f"https://raw.githubusercontent.com/{repo}/{sha}/{video.name}"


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


def main():
    registo = json.loads(REGISTO.read_text()) if REGISTO.exists() else {"publicados": []}
    feitos = set(registo["publicados"])
    fila = [t for t in listar_fila(os.environ["FILA_URL"]) if chave(t["nome"]) not in feitos]
    if not fila:
        print("Fila vazia: nada para publicar hoje.")
        return
    trab = fila[0]
    print(f"Trabalho de hoje: {trab['nome']} ({len(trab['ficheiros'])} ficheiros); "
          f"ficam {len(fila) - 1} na fila.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        entrada = tmp / "entrada"
        entrada.mkdir()
        for fid, nome in trab["ficheiros"]:
            destino = entrada / (f"pronto{Path(nome).suffix}" if trab["solto"] else nome)
            gdown.download(id=fid, output=str(destino), quiet=True)
        gancho = (entrada / "gancho.txt").read_text(encoding="utf-8").strip() \
            if (entrada / "gancho.txt").exists() else ""
        legenda = (entrada / "legenda.txt").read_text(encoding="utf-8").strip() \
            if (entrada / "legenda.txt").exists() else ""

        hoje = dt.date.today().isoformat()
        video = tmp / f"{hoje}_{slug(trab['nome'])}.mp4"
        subprocess.run([sys.executable, str(EDITOR), str(entrada), str(video)], check=True)

        if os.environ.get("SIMULAR") == "1":
            out = RAIZ / "simulacao" / video.name
            out.parent.mkdir(exist_ok=True)
            shutil.copy(video, out)
            print(f"SIMULAÇÃO: vídeo guardado em {out}; nada publicado.")
            return

        url = alojar(video, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
        print("Link público:", url)
        esperar_link(url)

    ok = chamar_make({"segredo": os.environ["MAKE_SEGREDO"], "nome": trab["nome"],
                      "video_url": url, "legenda": legenda, "gancho": gancho})
    if not ok:
        raise SystemExit("O Make não confirmou a publicação (ver WhatsApp / histórico do Make).")

    registo["publicados"].append(chave(trab["nome"]))
    REGISTO.write_text(json.dumps(registo, indent=2))
    git("-c", "user.name=reels-bot", "-c", "user.email=reels-bot@users.noreply.github.com",
        "commit", "-q", "-am", f"Publicado: reel de {dt.date.today().isoformat()}")
    git("push", "-q")
    print("Concluído.")


if __name__ == "__main__":
    main()
