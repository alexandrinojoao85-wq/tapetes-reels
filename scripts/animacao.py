#!/usr/bin/env python3
"""
Vídeo animado (motion graphics) a partir de um guião JSON, com o visual da marca.

Guião (gerado pela IA no ciclo diário, ou escrito à mão):
{
  "formato": "dicas" | "mitos" | "sabia_que" | "processo" | "faq" | "promo",
  "cenas": [
    {"tipo": "titulo",   "texto": "3 sinais de que o sofá precisa de lavagem", "sub": "o 3.º surpreende"},
    {"tipo": "ponto",    "n": 1, "titulo": "Cheiro a mofo", "texto": "Humidade e ácaros escondidos no estofo."},
    {"tipo": "mito",     "mito": "Bicarbonato limpa tudo", "verdade": "Pode manchar e não tira a sujidade do fundo."},
    {"tipo": "facto",    "texto": "Um colchão pode ter milhões de ácaros."},
    {"tipo": "pergunta", "pergunta": "Recolhem em casa?", "resposta": "Sim! Recolhemos e entregamos no Kilamba."}
  ]
}
Uso: python scripts/animacao.py guiao.json saida.mp4
"""
import json
import random
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import editar_reel as ed  # noqa: E402

W, H, FPS = ed.W, ed.H, ed.FPS
CFG = ed.CFG
TQ = "#" + CFG["cor_principal"][2:]
ESCURO = "#" + CFG["cor_escura"][2:]
CLARO = "#" + CFG["cor_clara"][2:]
VERMELHO = "#" + CFG["cor_antes"][2:]
VERDE = "#" + CFG["cor_depois"][2:]
CARTAO_W = 960


def fonte(caminho, tam):
    return ImageFont.truetype(str(caminho), tam)


def quebrar(txt, f, largura):
    """Quebra o texto em linhas que caibam na largura (px)."""
    palavras, linhas, atual = txt.split(), [], ""
    for p in palavras:
        teste = (atual + " " + p).strip()
        if f.getlength(teste) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    return linhas


def icone(d, tipo, cx, cy, r, cor):
    if tipo == "check":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=cor)
        d.line([(cx - r * .45, cy), (cx - r * .1, cy + r * .38), (cx + r * .5, cy - r * .35)],
               fill="white", width=max(6, r // 5), joint="curve")
    elif tipo == "x":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=cor)
        k = r * .4
        d.line([(cx - k, cy - k), (cx + k, cy + k)], fill="white", width=max(6, r // 5))
        d.line([(cx - k, cy + k), (cx + k, cy - k)], fill="white", width=max(6, r // 5))
    elif tipo == "brilho":
        pts = []
        for i in range(8):
            rr = r if i % 2 == 0 else r * .32
            import math
            a = math.pi / 4 * i - math.pi / 2
            pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        d.polygon(pts, fill=cor)
    elif tipo == "pergunta":
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=cor)
        f = fonte(ed.F_FORTE, int(r * 1.4))
        d.text((cx, cy + 2), "?", font=f, fill="white", anchor="mm")


def cartao(linhas_spec, destino, cor_barra=TQ, icone_tipo=None, cor_icone=TQ, etiqueta=None,
           cor_etiqueta=TQ):
    """
    Desenha um cartão branco arredondado com sombra. linhas_spec: lista de (texto, fonte, tamanho, cor).
    Devolve (largura, altura) do PNG.
    """
    pad, margem_ic = 56, (130 if icone_tipo else 0)
    largura_txt = CARTAO_W - 2 * pad - margem_ic
    blocos, altura = [], pad
    if etiqueta:
        altura += 78
    for txt, f_path, tam, cor in linhas_spec:
        f = fonte(f_path, tam)
        ls = quebrar(txt, f, largura_txt)
        alt_l = int(tam * 1.18)
        blocos.append((ls, f, cor, alt_l))
        altura += alt_l * len(ls) + 14
    altura += pad - 14
    altura = max(altura, 220)
    som = 30
    im = Image.new("RGBA", (CARTAO_W + 2 * som, altura + 2 * som), (0, 0, 0, 0))
    sombra = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rounded_rectangle((som, som + 14, som + CARTAO_W, som + altura + 14),
                                             radius=42, fill=(0, 0, 0, 90))
    im = Image.alpha_composite(im, sombra.filter(ImageFilter.GaussianBlur(16)))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((som, som, som + CARTAO_W, som + altura), radius=42, fill="white")
    d.rounded_rectangle((som, som, som + 22, som + altura), radius=11, fill=cor_barra)
    y = som + pad
    x0 = som + pad + margem_ic
    if etiqueta:
        fe = fonte(ed.F_FORTE, 40)
        lw = fe.getlength(etiqueta)
        d.rounded_rectangle((x0, y - 6, x0 + lw + 44, y + 58), radius=29, fill=cor_etiqueta)
        d.text((x0 + 22, y + 26), etiqueta, font=fe, fill="white", anchor="lm")
        y += 78
    if icone_tipo:
        icone(d, icone_tipo, som + pad + 52, som + altura // 2, 50, cor_icone)
    for ls, f, cor, alt_l in blocos:
        for l in ls:
            d.text((x0, y), l, font=f, fill=cor)
            y += alt_l
        y += 14
    im.save(destino)
    return im.size


def titulo_png(texto, sub, destino):
    """Título grande em letra script, branco com contorno, sem cartão."""
    f = fonte(ed.F_SCRIPT, 150)
    fs = fonte(ed.F_FORTE, 50)
    ls = quebrar(texto, f, 960)[:4]
    alt = int(150 * 1.05) * len(ls) + (110 if sub else 0) + 60
    im = Image.new("RGBA", (W, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    y = 20
    for l in ls:
        d.text((W // 2, y), l, font=f, fill="white", anchor="ma", stroke_width=6, stroke_fill=ESCURO)
        y += int(150 * 1.05)
    if sub:
        lw = fs.getlength(sub)
        d.rounded_rectangle((W // 2 - lw / 2 - 34, y + 18, W // 2 + lw / 2 + 34, y + 96), radius=39,
                            fill=ESCURO)
        d.text((W // 2, y + 57), sub, font=fs, fill="white", anchor="mm")
    im.save(destino)
    return im.size


def numero_png(n, destino):
    im = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((10, 10, 210, 210), fill="white")
    d.ellipse((22, 22, 198, 198), fill=TQ)
    d.text((110, 112), str(n), font=fonte(ed.F_FORTE, 120), fill="white", anchor="mm")
    im.save(destino)
    return im.size


def duracao(*textos):
    n = sum(len(t or "") for t in textos)
    return round(min(6.0, max(2.8, 1.6 + n * 0.045)), 2)


def preparar_cena(c, i, tmp):
    """Desenha os PNG da cena e devolve [(png, w, h, y_final, entra_em)], duração."""
    tipo = c.get("tipo")
    pngs = []
    if tipo == "titulo":
        p = tmp / f"c{i}_t.png"
        w, h = titulo_png(c["texto"], c.get("sub"), p)
        pngs.append((p, w, h, (H - h) // 2 - 40, 0.15))
        return pngs, duracao(c["texto"], c.get("sub")) + 0.4
    if tipo == "ponto":
        pn = tmp / f"c{i}_n.png"
        numero_png(c.get("n", i), pn)
        p = tmp / f"c{i}_p.png"
        w, h = cartao([(c["titulo"], ed.F_FORTE, 74, ESCURO), (c.get("texto", ""), ed.F_MEDIA, 54, "#333333")],
                      p, icone_tipo="check", cor_icone=VERDE)
        y = (H - h) // 2 + 60
        pngs += [(pn, 220, 220, y - 200, 0.1), (p, w, h, y, 0.3)]
        return pngs, duracao(c["titulo"], c.get("texto"))
    if tipo == "mito":
        p1, p2 = tmp / f"c{i}_m.png", tmp / f"c{i}_v.png"
        w1, h1 = cartao([(c["mito"], ed.F_FORTE, 64, ESCURO)], p1, cor_barra=VERMELHO, icone_tipo="x",
                        cor_icone=VERMELHO, etiqueta="MITO", cor_etiqueta=VERMELHO)
        w2, h2 = cartao([(c["verdade"], ed.F_MEDIA, 56, "#222222")], p2, cor_barra=VERDE,
                        icone_tipo="check", cor_icone=VERDE, etiqueta="VERDADE", cor_etiqueta=VERDE)
        y1 = (H - h1 - h2 - 40) // 2 + 40
        d1 = duracao(c["mito"])
        pngs += [(p1, w1, h1, y1, 0.15), (p2, w2, h2, y1 + h1 + 10, min(2.2, d1 - 0.6))]
        return pngs, round(d1 + duracao(c["verdade"]) - 0.8, 2)
    if tipo == "pergunta":
        p1, p2 = tmp / f"c{i}_q.png", tmp / f"c{i}_r.png"
        w1, h1 = cartao([(c["pergunta"], ed.F_FORTE, 66, ESCURO)], p1, icone_tipo="pergunta", cor_icone=TQ)
        w2, h2 = cartao([(c["resposta"], ed.F_MEDIA, 56, "#222222")], p2, cor_barra=VERDE,
                        icone_tipo="check", cor_icone=VERDE)
        y1 = (H - h1 - h2 - 40) // 2 + 40
        d1 = duracao(c["pergunta"])
        pngs += [(p1, w1, h1, y1, 0.15), (p2, w2, h2, y1 + h1 + 10, min(2.0, d1 - 0.5))]
        return pngs, round(d1 + duracao(c["resposta"]) - 0.8, 2)
    # "facto" e qualquer outro tipo: um cartão com brilho
    p = tmp / f"c{i}_f.png"
    txt = c.get("texto") or c.get("titulo") or ""
    w, h = cartao([(txt, ed.F_FORTE, 68, ESCURO)], p, icone_tipo="brilho", cor_icone=CLARO,
                  etiqueta=c.get("etiqueta", "SABIA QUE?"), cor_etiqueta=TQ)
    pngs.append((p, w, h, (H - h) // 2 + 40, 0.15))
    return pngs, duracao(txt)


def render_cena(c, i, out, t0, sprite, tmp):
    pngs, dur = preparar_cena(c, i, tmp)
    tq, escuro, claro = CFG["cor_principal"], CFG["cor_escura"], CFG["cor_clara"]
    entradas = ["-f", "lavfi", "-t", f"{dur}", "-i",
                f"gradients=s={W}x{H}:c0={escuro}:c1={tq}:c2={claro}:nb_colors=3:type=linear:"
                f"x0=0:y0=0:x1={W}:y1={H}:speed=0.012:r={FPS}:seed=7"]
    n_in = 1
    i_spr = None
    if sprite:
        entradas += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(sprite)]
        i_spr, n_in = n_in, n_in + 1
    i_logo = None
    if ed.LOGO.exists():
        entradas += ed.logo_entrada(dur)
        i_logo, n_in = n_in, n_in + 1
    idx_png = []
    for p, *_ in pngs:
        entradas += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur}", "-i", str(p)]
        idx_png.append(n_in)
        n_in += 1
    entradas += ["-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo"]
    i_sil = n_in

    partes = [f"[0:v]format=yuv420p,vignette=PI/6[g0]"]
    if i_spr is not None:
        bol, atual = ed.camada_bolhas("[g0]", i_spr, t0)
        partes.append(bol)
    else:
        atual = "[g0]"
    if i_logo is not None:
        partes.append(f"[{i_logo}:v]scale={ed.LOGO_TAM}:{ed.LOGO_TAM},format=rgba[lg]")
        partes.append(f"{atual}[lg]overlay=(W-w)/2:40:format=auto[m0]")
        atual = "[m0]"
    for k, ((p, w, h, y, ini), ip) in enumerate(zip(pngs, idx_png)):
        fim = dur - 0.35
        partes.append(f"[{ip}:v]format=rgba,fade=t=in:st={ini:.2f}:d=0.35:alpha=1,"
                      f"fade=t=out:st={fim - 0.05:.2f}:d=0.35:alpha=1[p{k}]")
        y_anim = f"{y}+90*max(0\\,1-(t-{ini:.2f})/0.4)"
        partes.append(f"{atual}[p{k}]overlay=x=(W-w)/2:y='{y_anim}':format=auto[o{k}]")
        atual = f"[o{k}]"
    partes.append(f"{atual}format=yuv420p[v]")
    ed.run(["ffmpeg", "-y", *entradas, "-filter_complex", ";".join(partes), "-map", "[v]",
            "-map", f"{i_sil}:a", "-t", f"{dur}", *ed.V_ENC, *ed.A_ENC, str(out)])
    return dur


def misturar_audio(junto, total, instantes, saida):
    """Música da marca + whoosh nas transições (igual aos Reels de fotos)."""
    musicas = sorted(p for p in ed.MUSICA_DIR.glob("*") if p.suffix.lower() in {".mp3", ".m4a", ".wav", ".aac"})
    entradas, grafo, mistura, idx = ["-i", str(junto)], ["[0:a]volume=0[a0]"], ["[a0]"], 1
    if musicas:
        m = random.choice(musicas)
        entradas += ["-stream_loop", "-1", "-i", str(m)]
        grafo.append(f"[{idx}:a]volume={CFG['volume_musica']},afade=t=in:d=0.6,"
                     f"afade=t=out:st={max(total - 1.8, 0):.2f}:d=1.8,atrim=0:{total:.2f}[mus]")
        mistura.append("[mus]")
        idx += 1
    if ed.WHOOSH.exists() and instantes:
        entradas += ["-i", str(ed.WHOOSH)]
        n = len(instantes)
        grafo.append(f"[{idx}:a]volume={CFG.get('volume_whoosh', 0.5)},asplit={n}" +
                     "".join(f"[w{i}]" for i in range(n)))
        for i, t in enumerate(instantes):
            ms = max(0, int((t - 0.15) * 1000))
            grafo.append(f"[w{i}]adelay={ms}|{ms}[wd{i}]")
            mistura.append(f"[wd{i}]")
    grafo.append("".join(mistura) + f"amix=inputs={len(mistura)}:duration=first:dropout_transition=0:"
                 f"normalize=0,alimiter=limit=0.9,aresample=48000[a]")
    ed.run(["ffmpeg", "-y", *entradas, "-filter_complex", ";".join(grafo), "-map", "0:v", "-map", "[a]",
            "-c:v", "copy", *ed.A_ENC, "-t", f"{total:.2f}", "-movflags", "+faststart", str(saida)])


def main(guiao_path, saida):
    guiao = json.loads(Path(guiao_path).read_text(encoding="utf-8"))
    cenas = [c for c in guiao.get("cenas", []) if isinstance(c, dict)][:7]
    if not cenas:
        raise SystemExit("Guião sem cenas.")
    saida = Path(saida)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        sprite = tmp / "bolha.png"
        ed.sprite_bolha(sprite)
        partes, duracoes, t0 = [], [], 0.0
        for i, c in enumerate(cenas):
            out = tmp / f"s{i:02d}.mp4"
            d = render_cena(c, i, out, t0, sprite, tmp)
            partes.append(out)
            duracoes.append(d)
            t0 += d - ed.TRANS
        fim = tmp / "fim.mp4"
        duracoes.append(ed.cartao_final(fim, None, float(CFG["duracao_final"])))
        partes.append(fim)
        junto = tmp / "junto.mp4"
        total, instantes = ed.juntar(partes, duracoes, junto)
        saida.parent.mkdir(parents=True, exist_ok=True)
        misturar_audio(junto, total, instantes, saida)
    print(f"OK {saida} ({total:.1f}s, {len(cenas)} cenas, animação)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
