#!/usr/bin/env python3
"""
Monta um Reel 9:16 (1080x1920) a partir dos clipes/fotos de um trabalho.

Visual:
  - cada foto/vídeo aparece INTEIRO (sem cortes), sobre um fundo desfocado da própria imagem;
  - zoom lento, transições suaves, marca no topo, frase de abertura no início;
  - limpeza de ruído, nitidez e cor para fotos de telemóvel/WhatsApp;
  - cartão final curto com chamada para o WhatsApp.

Pasta de entrada (um trabalho):
  antes*.mp4|jpg   -> etiqueta "ANTES"      depois*.mp4|jpg -> etiqueta "DEPOIS"
  pronto*.mp4      -> vídeo já editado (só leva moldura, marca e cartão final)
  outros ficheiros -> entram sem etiqueta, por ordem alfabética
  gancho.txt       -> frase de abertura (opcional)

Uso: python scripts/editar_reel.py <pasta_trabalho> <saida.mp4>
"""
import json
import random
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
F_SCRIPT = RAIZ / "assets/fonts/Cookie-Regular.ttf"     # próxima da letra "Tapetes" do logótipo
F_FORTE = RAIZ / "assets/fonts/Quicksand-Bold.ttf"      # próxima do texto pequeno do logótipo
F_MEDIA = RAIZ / "assets/fonts/Quicksand-Medium.ttf"
LOGO = RAIZ / "assets/logo.png"
MUSICA_DIR = RAIZ / "assets/musica"
WHOOSH = RAIZ / "assets/sfx/whoosh.wav"

W, H, FPS = 1080, 1920, 30
AREA_Y0, AREA_Y1 = 300, 1600          # zona onde a foto aparece
AREA_W = 960
TRANS = 0.5                           # duração das transições (s)
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm"}
FOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
V_ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-g", str(FPS * 2), "-maxrate", "4.5M", "-bufsize", "8M"]
A_ENC = ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
MELHORAR = "hqdn3d=1.5:1.5:3:3,unsharp=5:5:0.7:5:5:0,eq=contrast=1.06:saturation=1.15:gamma=1.02"


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-4000:])
        raise SystemExit(f"Falhou: {' '.join(map(str, cmd[:8]))} ...")


def info(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,width,height:stream_tags=rotate:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    w, h = v.get("width", 1080), v.get("height", 1920)
    if str(v.get("tags", {}).get("rotate", "0")) in ("90", "270", "-90"):
        w, h = h, w
    audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    return w, h, float(d.get("format", {}).get("duration") or 0), audio


def esc(txt):
    return (txt.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’")
            .replace("%", "\\%").replace(",", "\\,"))


def texto(t, fonte, tam, y, cor="white", caixa=None, borda=22, x="(w-text_w)/2",
          ini=None, fim=None, sombra=True):
    """drawtext com entrada/saída suave (alpha)."""
    partes = [f"drawtext=fontfile='{fonte}':text='{esc(t)}':fontsize={tam}:fontcolor={cor}",
              f"x={x}:y={y}"]
    if caixa:
        partes.append(f"box=1:boxcolor={caixa}:boxborderw={borda}")
    elif sombra:
        partes.append("shadowcolor=black@0.55:shadowx=0:shadowy=3")
    if ini is not None or fim is not None:
        a, b = ini or 0, fim or 999
        partes.append(f"alpha='if(lt(t,{a}),0,if(lt(t,{a}+0.3),(t-{a})/0.3,"
                      f"if(lt(t,{b}-0.3),1,if(lt(t,{b}),({b}-t)/0.3,0))))'")
    return ":".join(partes)


LOGO_TAM = 220   # diâmetro do emblema no topo


def logo_entrada(dur):
    return ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(LOGO)] if LOGO.exists() else []


def marca_topo(base, idx_logo):
    """Emblema da marca no topo (ou o nome, se não houver logótipo)."""
    if idx_logo is None:
        return f"{base},{texto(CFG['marca'], F_SCRIPT, 72, 120)}"
    return (f"[{idx_logo}:v]scale={LOGO_TAM}:{LOGO_TAM},format=rgba[lg];"
            f"{base}[b0];[b0][lg]overlay=(W-w)/2:40:format=auto")



BOLHAS = [  # (x base, tamanho, velocidade px/s, fase, amplitude lateral)
    (90, 95, 95, 0, 25), (260, 55, 140, 600, 15), (430, 140, 70, 1300, 30), (620, 75, 120, 300, 20),
    (800, 115, 85, 900, 28), (960, 60, 150, 1600, 18), (170, 80, 110, 1100, 22), (720, 50, 160, 200, 12),
    (540, 65, 105, 1800, 20), (330, 100, 80, 450, 26),
]


def sprite_bolha(destino):
    """Desenha uma bolha de sabão (anel translúcido com brilho) em PNG com transparência."""
    from PIL import Image, ImageDraw, ImageFilter
    n = 256
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((8, 8, n - 8, n - 8), fill=(255, 255, 255, 40), outline=(255, 255, 255, 200), width=8)
    d.ellipse((60, 46, 118, 92), fill=(255, 255, 255, 170))
    d.ellipse((n - 80, n - 70, n - 56, n - 50), fill=(255, 255, 255, 90))
    im.filter(ImageFilter.GaussianBlur(1.6)).save(destino)


def camada_bolhas(base, idx_sprite, t0):
    """Sobrepõe bolhas a subir; t0 = tempo acumulado, para continuarem de um segmento ao outro."""
    if idx_sprite is None:
        return base
    partes = [f"[{idx_sprite}:v]split={len(BOLHAS)}" + "".join(f"[s{i}]" for i in range(len(BOLHAS)))]
    atual = base
    for i, (x, tam, vel, fase, amp) in enumerate(BOLHAS):
        partes.append(f"[s{i}]scale={tam}:{tam}[b{i}]")
        y = f"{H}-mod((t+{t0:.3f})*{vel}+{fase}\\,{H + 200})"
        xx = f"{x}+{amp}*sin((t+{t0:.3f})*1.3+{i})"
        partes.append(f"{atual}[b{i}]overlay=x='{xx}':y='{y}':format=auto[o{i}]")
        atual = f"[o{i}]"
    return ";".join(partes), atual


def dims_dentro(w, h):
    esc_ = min(AREA_W / w, (AREA_Y1 - AREA_Y0) / h)
    fw, fh = int(w * esc_) // 2 * 2, int(h * esc_) // 2 * 2
    return fw, fh, (W - fw) // 2, AREA_Y0 + ((AREA_Y1 - AREA_Y0) - fh) // 2


def segmento(src, out, dur, rotulo=None, cor=None, gancho=None, rodape=None, t0=0.0, sprite=None):
    """Foto/vídeo inteiro sobre fundo turquesa animado (cores da marca) + bolhas + textos."""
    src = Path(src)
    foto = src.suffix.lower() in FOTO_EXT
    w, h, dur_orig, tem_audio = info(src)
    if not foto and dur_orig:
        dur = min(dur, dur_orig)
    fw, fh, fx, fy = dims_dentro(w, h)
    frames = int(round(dur * FPS))
    tq, escuro, claro = CFG["cor_principal"], CFG["cor_escura"], CFG["cor_clara"]

    entradas = []
    def entrada(*args):
        entradas.extend(args)
        return sum(1 for a in entradas if a == "-i") - 1

    if foto:
        i_src = entrada("-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(src))
        primeiro = (f"[{i_src}:v]{MELHORAR},scale={fw*2}:{fh*2},setsar=1,"
                    f"zoompan=z='1+0.06*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                    f":d=1:s={fw}x{fh}:fps={FPS}[fg];")
        tem_audio = False
    else:
        i_src = entrada("-t", f"{dur}", "-i", str(src))
        primeiro = f"[{i_src}:v]fps={FPS},{MELHORAR},scale={fw}:{fh},setsar=1[fg];"
    i_logo = entrada(*logo_entrada(dur)) if LOGO.exists() else None
    i_grad = entrada("-f", "lavfi", "-t", f"{dur}", "-i",
                     f"gradients=s={W}x{H}:c0={escuro}:c1={tq}:c2={claro}:nb_colors=3:type=linear:"
                     f"x0=0:y0=0:x1={W}:y1={H}:speed=0.012:r={FPS}:seed=7")
    i_spr = entrada("-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(sprite)) if sprite else None
    i_sil = None if tem_audio else entrada("-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo")

    fundo = (f"[{i_src}:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             f"gblur=sigma=32,format=gbrp[ph];[{i_grad}:v]format=gbrp[gr];"
             f"[gr][ph]blend=all_mode=softlight:all_opacity=0.55,vignette=PI/5,format=yuv420p[g0];")
    bolhas, depois_bolhas = camada_bolhas("[g0]", i_spr, t0) if i_spr is not None else ("", "[g0]")
    moldura = (f"{depois_bolhas}drawbox=x={fx+12}:y={fy+16}:w={fw}:h={fh}:color=black@0.35:t=fill,"
               f"drawbox=x={fx-7}:y={fy-7}:w={fw+14}:h={fh+14}:color=white@0.95:t=fill[bg];")
    camadas = []
    if rotulo:
        camadas.append(texto(rotulo, F_FORTE, 46, fy + 36, caixa=f"{cor}@0.95", borda=18,
                             x=f"{fx+36}", ini=TRANS, fim=dur - TRANS))
    if gancho:
        linhas = textwrap.wrap(gancho, width=22)[:2]
        y0 = AREA_Y1 + 55 if len(linhas) == 1 else AREA_Y1 + 28
        for i, l in enumerate(linhas):
            ini_l = 0.2 + i * 0.12
            y_anim = f"'{y0 + i * 112}+60*max(0\\,1-(t-{ini_l})/0.35)'"
            camadas.append(texto(l, F_SCRIPT, 100, y_anim, caixa=f"{escuro}@0.92",
                                 borda=22, ini=ini_l, fim=dur - TRANS))
    elif rodape:
        camadas.append(texto(rodape, F_FORTE, 44, AREA_Y1 + 100, cor="white", ini=TRANS,
                             fim=dur - TRANS))
    sobre = f"[bg][fg]overlay={fx}:{fy}:format=auto"
    if camadas:
        sobre += "," + ",".join(camadas)
    grafo = (primeiro + fundo + (bolhas + ";" if bolhas else "") + moldura +
             marca_topo(sobre, i_logo) + ",format=yuv420p[v]")

    if tem_audio:
        grafo += f";[{i_src}:a]aresample=48000,aformat=channel_layouts=stereo[a]"
        mapa = ["-map", "[v]", "-map", "[a]"]
    else:
        mapa = ["-map", "[v]", "-map", f"{i_sil}:a"]
    run(["ffmpeg", "-y", *entradas, "-filter_complex", grafo, *mapa, "-t", f"{dur}",
         *V_ENC, *A_ENC, str(out)])
    return dur


def cartao_final(out, fundo_src, dur):
    """Cartão final branco com o emblema, como o logótipo da marca."""
    c, tq = CFG, CFG["cor_principal"]
    escuro = "0x1A1A1A"
    linhas = [
        texto(c["final_titulo"], F_SCRIPT, 128, 860, cor=tq, sombra=False, ini=0.25),
        texto(c["final_servicos"], F_FORTE, 44, 1030, cor=escuro, sombra=False, ini=0.45),
        texto(c["final_frase"], F_MEDIA, 42, 1095, cor=escuro, sombra=False, ini=0.55),
        texto(c["final_botao"], F_FORTE, 48, 1250, caixa=tq, borda=36, ini=0.75),
        texto(c["final_rodape"], F_MEDIA, 38, 1395, cor=f"{escuro}@0.75", sombra=False, ini=0.95),
    ]
    entradas = ["-f", "lavfi", "-t", f"{dur}", "-i", f"color=c=white:s={W}x{H}:r={FPS}"]
    base = (f"[0:v]drawbox=x=0:y={H-70}:w={W}:h=70:color={tq}:t=fill,"
            f"drawbox=x=0:y=0:w={W}:h=18:color={tq}:t=fill,setsar=1")
    if LOGO.exists():
        entradas += logo_entrada(dur)
        grafo = (f"[1:v]scale=560:560,format=rgba,fade=t=in:st=0:d=0.35:alpha=1[lg];"
                 f"{base}[b];[b][lg]overlay=(W-w)/2:210:format=auto,{','.join(linhas)},format=yuv420p[v]")
        ia = 2
    else:
        grafo = f"{base},{','.join(linhas)},format=yuv420p[v]"
        ia = 1
    cmd = ["ffmpeg", "-y", *entradas, "-f", "lavfi", "-t", f"{dur}", "-i",
           "anullsrc=r=48000:cl=stereo", "-filter_complex", grafo, "-map", "[v]",
           "-map", f"{ia}:a", "-t", f"{dur}", *V_ENC, *A_ENC, str(out)]
    run(cmd)
    return dur


def juntar(partes, duracoes, saida_tmp):
    """Encadeia os segmentos com transições suaves (xfade + acrossfade)."""
    if len(partes) == 1:
        Path(saida_tmp).write_bytes(Path(partes[0]).read_bytes())
        return duracoes[0], []
    entradas = []
    for p in partes:
        entradas += ["-i", str(p)]
    efeitos = CFG.get("transicoes", ["zoomin", "slideleft", "circleopen", "smoothup", "radial"])
    grafo, v_ant, a_ant, acum, instantes = [], "[0:v]", "[0:a]", duracoes[0], []
    for i in range(1, len(partes)):
        ef = efeitos[(i - 1) % len(efeitos)]
        off = acum - TRANS
        instantes.append(off)
        grafo.append(f"{v_ant}[{i}:v]xfade=transition={ef}:duration={TRANS}:offset={off:.3f}[v{i}]")
        grafo.append(f"{a_ant}[{i}:a]acrossfade=d={TRANS}[a{i}]")
        v_ant, a_ant = f"[v{i}]", f"[a{i}]"
        acum = off + duracoes[i]
    run(["ffmpeg", "-y", *entradas, "-filter_complex", ";".join(grafo),
         "-map", v_ant, "-map", a_ant, *V_ENC, *A_ENC, str(saida_tmp)])
    return acum, instantes


def ordenar(pasta):
    ficheiros = sorted(p for p in Path(pasta).iterdir()
                       if p.is_file() and p.suffix.lower() in VIDEO_EXT | FOTO_EXT)
    pronto = [p for p in ficheiros if p.stem.lower().startswith("pronto")]
    if pronto:
        return [(pronto[0], None, None, 90.0)], "pronto"
    antes = [p for p in ficheiros if p.stem.lower().startswith("antes")]
    depois = [p for p in ficheiros if p.stem.lower().startswith("depois")]
    outros = [p for p in ficheiros if p not in antes + depois]
    df, dv = float(CFG["duracao_foto"]), float(CFG["duracao_max_clipe"])
    dur = lambda p: df if p.suffix.lower() in FOTO_EXT else dv
    seq = [(p, "ANTES", CFG["cor_antes"], dur(p)) for p in antes]
    seq += [(p, None, None, dur(p)) for p in outros]
    seq += [(p, "DEPOIS", CFG["cor_depois"], dur(p)) for p in depois]
    return seq, ("antes_depois" if antes or depois else "galeria")


def main(pasta, saida):
    pasta, saida = Path(pasta), Path(saida)
    seq, tipo = ordenar(pasta)
    if not seq:
        raise SystemExit("Sem clipes nesta pasta.")
    gancho_txt = pasta / "gancho.txt"
    if gancho_txt.exists():
        gancho = gancho_txt.read_text(encoding="utf-8").strip()
    else:
        gancho = random.choice(CFG["ganchos_antes_depois" if tipo == "antes_depois" else "ganchos"])
    rodapes = CFG["rodapes"]

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        sprite = tmp / "bolha.png"
        try:
            sprite_bolha(sprite)
        except Exception as e:  # sem Pillow: segue sem bolhas
            print("Aviso: sem bolhas no fundo:", e)
            sprite = None
        partes, duracoes, t0 = [], [], 0.0
        for i, (src, rot, cor, d) in enumerate(seq):
            out = tmp / f"p{i:02d}.mp4"
            g = gancho if i == 0 and tipo != "pronto" else None
            r = None if g else rodapes[i % len(rodapes)]
            dd = segmento(src, out, d + (0.6 if g else 0), rot, cor, g, r, t0=t0, sprite=sprite)
            duracoes.append(dd)
            partes.append(out)
            t0 += dd - TRANS  # o segmento seguinte começa sobreposto pela transição
        fundo = next((s_ for s_, *_ in seq if s_.suffix.lower() in FOTO_EXT), None)
        if fundo is None:
            fundo = tmp / "fundo.jpg"
            run(["ffmpeg", "-y", "-ss", "0.5", "-i", str(seq[0][0]), "-frames:v", "1", str(fundo)])
        fim = tmp / "fim.mp4"
        duracoes.append(cartao_final(fim, fundo, float(CFG["duracao_final"])))
        partes.append(fim)
        junto = tmp / "junto.mp4"
        total, instantes = juntar(partes, duracoes, junto)

        # Áudio final: música + whoosh nas transições + som original (baixo) dos vídeos
        musicas = sorted(p for p in MUSICA_DIR.glob("*") if p.suffix.lower() in {".mp3", ".m4a", ".wav", ".aac"})
        saida.parent.mkdir(parents=True, exist_ok=True)
        entradas, grafo, mistura = ["-i", str(junto)], [], []
        vo = CFG["volume_audio_original_com_musica"] if musicas else 1.0
        grafo.append(f"[0:a]volume={vo}[a0]")
        mistura.append("[a0]")
        idx = 1
        if musicas:
            m = random.choice(musicas)
            entradas += ["-stream_loop", "-1", "-i", str(m)]
            grafo.append(f"[{idx}:a]volume={CFG['volume_musica']},afade=t=in:d=0.6,"
                         f"afade=t=out:st={max(total - 1.8, 0):.2f}:d=1.8,atrim=0:{total:.2f}[mus]")
            mistura.append("[mus]")
            idx += 1
            print("Música:", m.name)
        if WHOOSH.exists() and instantes:
            entradas += ["-i", str(WHOOSH)]
            n = len(instantes)
            grafo.append(f"[{idx}:a]volume={CFG.get('volume_whoosh', 0.5)},asplit={n}" +
                         "".join(f"[w{i}]" for i in range(n)))
            for i, t in enumerate(instantes):
                ms = max(0, int((t - 0.15) * 1000))
                grafo.append(f"[w{i}]adelay={ms}|{ms}[wd{i}]")
                mistura.append(f"[wd{i}]")
        grafo.append("".join(mistura) + f"amix=inputs={len(mistura)}:duration=first:"
                     f"dropout_transition=0:normalize=0,alimiter=limit=0.9,aresample=48000[a]")
        run(["ffmpeg", "-y", *entradas, "-filter_complex", ";".join(grafo), "-map", "0:v",
             "-map", "[a]", "-c:v", "copy", *A_ENC, "-t", f"{total:.2f}",
             "-movflags", "+faststart", str(saida)])
    print(f"OK {saida} ({total:.1f}s, {len(seq)} imagens, {tipo})")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
