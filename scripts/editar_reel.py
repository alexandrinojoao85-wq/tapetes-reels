#!/usr/bin/env python3
"""
Monta um Reel 9:16 (1080x1920) a partir dos clipes de um trabalho.

Pasta de entrada (um trabalho):
  antes*.mp4|mov|jpg|png   -> segmentos com etiqueta "ANTES"
  depois*.mp4|mov|jpg|png  -> segmentos com etiqueta "DEPOIS"
  pronto*.mp4|mov          -> vídeo já editado (só normaliza e junta o cartão final)
  qualquer outro vídeo/foto -> entra sem etiqueta, por ordem alfabética
  gancho.txt (opcional)    -> frase de abertura; se faltar, usa uma de config.json

Saída: MP4 H.264 + AAC 48 kHz, 30 fps, moov no início (requisitos da API do Instagram).

Uso: python scripts/editar_reel.py <pasta_trabalho> <saida.mp4>
"""
import json
import random
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
FONTE_B = RAIZ / "assets/fonts/DejaVuSans-Bold.ttf"
FONTE = RAIZ / "assets/fonts/DejaVuSans.ttf"
LOGO = RAIZ / "assets/logo.png"
MUSICA_DIR = RAIZ / "assets/musica"

W, H, FPS = 1080, 1920, 30
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm"}
FOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-pix_fmt", "yuv420p",
       "-r", str(FPS), "-g", str(FPS * 2), "-b:v", "4M", "-maxrate", "4.5M", "-bufsize", "8M",
       "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit(f"Falhou: {' '.join(map(str, cmd[:6]))} ...")


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True)
    info = json.loads(r.stdout or "{}")
    tipos = {s.get("codec_type") for s in info.get("streams", [])}
    dur = float(info.get("format", {}).get("duration") or 0)
    return dur, "audio" in tipos


def esc(txt):
    """Escapa texto para o filtro drawtext."""
    return txt.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace("%", "\\%")


def etiqueta(texto, cor):
    return (f"drawtext=fontfile='{FONTE_B}':text='{esc(texto)}':fontsize=78:fontcolor=white:"
            f"box=1:boxcolor={cor}@0.92:boxborderw=28:x=(w-text_w)/2:y=170")


def texto_gancho(texto):
    linhas = textwrap.wrap(texto, width=22)[:3]
    partes = []
    for i, linha in enumerate(linhas):
        partes.append(f"drawtext=fontfile='{FONTE_B}':text='{esc(linha)}':fontsize=66:fontcolor=white:"
                      f"borderw=6:bordercolor=black@0.85:x=(w-text_w)/2:y=h-640+{i * 90}:enable='lt(t,2.8)'")
    return ",".join(partes)


def segmento(src, out, rotulo=None, cor=None, gancho=None, max_dur=6.0):
    """Normaliza um clipe ou foto para 1080x1920 com textos sobrepostos."""
    src = Path(src)
    foto = src.suffix.lower() in FOTO_EXT
    cobrir = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    if foto:
        dur = float(CFG["duracao_foto"])
        frames = int(dur * FPS)
        base = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
                f"zoompan=z='min(zoom+0.0009,1.10)':d={frames}:s={W}x{H}:fps={FPS},setsar=1")
        entradas = ["-loop", "1", "-t", f"{dur}", "-i", str(src)]
        tem_audio = False
    else:
        dur_orig, tem_audio = probe(src)
        dur = min(max_dur, dur_orig) if dur_orig else max_dur
        base = f"{cobrir},fps={FPS}"
        entradas = ["-t", f"{dur}", "-i", str(src)]

    filtros = [base]
    if rotulo:
        filtros.append(etiqueta(rotulo, cor))
    if gancho:
        filtros.append(texto_gancho(gancho))
    filtros.append(f"fade=t=in:st=0:d=0.25")
    vf = ",".join(filtros)

    cmd = ["ffmpeg", "-y", *entradas]
    if tem_audio:
        af = "aresample=48000,aformat=channel_layouts=stereo"
        cmd += ["-filter_complex", f"[0:v]{vf}[v];[0:a]{af}[a]", "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo",
                "-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]", "-map", "1:a"]
    cmd += ["-t", f"{dur}", *ENC, str(out)]
    run(cmd)
    return dur


def cartao_final(out):
    dur = float(CFG["duracao_final"])
    linhas = CFG["cartao_final"]
    filtros = []
    y0 = 1060 if LOGO.exists() else 760
    filtros.append(f"drawtext=fontfile='{FONTE_B}':text='{esc(CFG['marca'])}':fontsize=56:fontcolor=white:"
                   f"x=(w-text_w)/2:y={y0 - 130}")
    for i, linha in enumerate(linhas):
        destaque = i == len(linhas) - 1
        fonte = FONTE_B if destaque else FONTE
        tam = 58 if destaque else 48
        box = ":box=1:boxcolor=0x25D366:boxborderw=26" if destaque else ""
        filtros.append(f"drawtext=fontfile='{fonte}':text='{esc(linha)}':fontsize={tam}:fontcolor=white{box}:"
                       f"x=(w-text_w)/2:y={y0 + i * 110 + (40 if destaque else 0)}")
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-t", f"{dur}", "-i",
           f"color=c={CFG['cor_principal']}:s={W}x{H}:r={FPS}"]
    if LOGO.exists():
        cmd += ["-loop", "1", "-t", f"{dur}", "-i", str(LOGO)]
        grafo = (f"[1:v]scale=520:-1[lg];[0:v][lg]overlay=(W-w)/2:330[b];"
                 f"[b]{','.join(filtros)},fade=t=in:st=0:d=0.3[v]")
        ia = 2
    else:
        grafo = f"[0:v]{','.join(filtros)},fade=t=in:st=0:d=0.3[v]"
        ia = 1
    cmd += ["-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo",
            "-filter_complex", grafo, "-map", "[v]", "-map", f"{ia}:a", "-t", f"{dur}", *ENC, str(out)]
    run(cmd)
    return dur


def ordenar(pasta):
    ficheiros = sorted(p for p in Path(pasta).iterdir()
                       if p.is_file() and p.suffix.lower() in VIDEO_EXT | FOTO_EXT)
    pronto = [p for p in ficheiros if p.stem.lower().startswith("pronto")]
    if pronto:
        return [(pronto[0], None, None, 90.0)]
    antes = [p for p in ficheiros if p.stem.lower().startswith("antes")]
    depois = [p for p in ficheiros if p.stem.lower().startswith("depois")]
    outros = [p for p in ficheiros if p not in antes + depois]
    mx = float(CFG["duracao_max_clipe"])
    seq = [(p, "ANTES", CFG["cor_antes"], mx) for p in antes]
    seq += [(p, None, None, mx) for p in outros]
    seq += [(p, "DEPOIS", CFG["cor_depois"], mx) for p in depois]
    return seq


def main(pasta, saida):
    pasta, saida = Path(pasta), Path(saida)
    seq = ordenar(pasta)
    if not seq:
        raise SystemExit("Sem clipes nesta pasta.")
    gancho_txt = pasta / "gancho.txt"
    gancho = (gancho_txt.read_text(encoding="utf-8").strip() if gancho_txt.exists()
              else random.choice(CFG["ganchos"]))
    eh_pronto = seq[0][0].stem.lower().startswith("pronto")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        partes, total = [], 0.0
        for i, (src, rot, cor, mx) in enumerate(seq):
            out = tmp / f"p{i:02d}.mp4"
            total += segmento(src, out, rot, cor, None if eh_pronto or i else gancho, mx)
            partes.append(out)
        fim = tmp / "fim.mp4"
        total += cartao_final(fim)
        partes.append(fim)

        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{p}'\n" for p in partes))
        junto = tmp / "junto.mp4"
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(junto)])

        musicas = sorted(p for p in MUSICA_DIR.glob("*") if p.suffix.lower() in {".mp3", ".m4a", ".wav", ".aac"})
        saida.parent.mkdir(parents=True, exist_ok=True)
        if musicas:
            m = random.choice(musicas)
            vo, vm = CFG["volume_audio_original_com_musica"], CFG["volume_musica"]
            grafo = (f"[0:a]volume={vo}[a0];[1:a]volume={vm},afade=t=out:st={max(total - 1.5, 0)}:d=1.5[a1];"
                     f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=0,"
                     f"aresample=48000[a]")
            run(["ffmpeg", "-y", "-i", str(junto), "-stream_loop", "-1", "-i", str(m),
                 "-filter_complex", grafo, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                 "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-t", f"{total}",
                 "-movflags", "+faststart", str(saida)])
        else:
            run(["ffmpeg", "-y", "-i", str(junto), "-c", "copy", "-movflags", "+faststart", str(saida)])
    print(f"OK {saida} ({total:.1f}s)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
