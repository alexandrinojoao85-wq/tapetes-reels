#!/usr/bin/env python3
"""
Monta um Reel a partir de clipes gerados por IA (Higgsfield), com o visual da marca:
emblema no topo, frase de abertura, legenda por clipe, aviso "Imagens criadas com IA",
transições com whoosh, música da marca e cartão final.

Uso: python scripts/montar_ia.py dados.json pasta_clipes saida.mp4
  dados.json = {"gancho": "...", "textos": ["...", "..."], ...}
  pasta_clipes = clipes já descarregados, por ordem (c00.mp4, c01.mp4, ...)
"""
import json
import sys
import tempfile
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import editar_reel as ed  # noqa: E402
from animacao import misturar_audio  # noqa: E402

W, H, FPS = ed.W, ed.H, ed.FPS
CFG = ed.CFG
AVISO = "Imagens criadas com IA"


def segmento_ia(src, out, texto=None, gancho=None, t0=0.0):
    w, h, dur, _ = ed.info(src)
    dur = max(2.0, min(dur or 5.0, 10.0))
    escuro = CFG["cor_escura"]
    entradas = ["-t", f"{dur}", "-i", str(src)]
    n = 1
    i_logo = None
    if ed.LOGO.exists():
        entradas += ed.logo_entrada(dur)
        i_logo, n = n, n + 1
    entradas += ["-f", "lavfi", "-t", f"{dur}", "-i", "anullsrc=r=48000:cl=stereo"]
    i_sil = n
    camadas = [ed.texto(AVISO, ed.F_MEDIA, 30, 70, x="w-text_w-40", caixa="black@0.45", borda=12)]
    if gancho:
        linhas = textwrap.wrap(gancho, width=20)[:3]
        y0 = 1380 - (len(linhas) - 1) * 56
        for i, l in enumerate(linhas):
            ini = 0.2 + i * 0.12
            y_anim = f"'{y0 + i * 112}+60*max(0\\,1-(t-{ini})/0.35)'"
            camadas.append(ed.texto(l, ed.F_SCRIPT, 104, y_anim, caixa=f"{escuro}@0.9", borda=22,
                                    ini=ini, fim=dur - ed.TRANS))
    elif texto:
        linhas = textwrap.wrap(texto, width=28)[:3]
        y0 = 1560 - (len(linhas) - 1) * 70
        for i, l in enumerate(linhas):
            camadas.append(ed.texto(l, ed.F_FORTE, 56, y0 + i * 72, caixa=f"{escuro}@0.85", borda=18,
                                    ini=ed.TRANS, fim=dur - ed.TRANS))
    base = (f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
            f"eq=saturation=1.08:contrast=1.04,{','.join(camadas)}")
    grafo = ed.marca_topo(base, i_logo) + ",format=yuv420p[v]"
    ed.run(["ffmpeg", "-y", *entradas, "-filter_complex", grafo, "-map", "[v]", "-map", f"{i_sil}:a",
            "-t", f"{dur}", *ed.V_ENC, *ed.A_ENC, str(out)])
    return dur


def main(dados_path, pasta, saida):
    dados = json.loads(Path(dados_path).read_text(encoding="utf-8"))
    clipes = sorted(p for p in Path(pasta).iterdir() if p.suffix.lower() in ed.VIDEO_EXT)
    if not clipes:
        raise SystemExit("Sem clipes de IA.")
    textos = dados.get("textos") or []
    saida = Path(saida)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        partes, duracoes, t0 = [], [], 0.0
        for i, c in enumerate(clipes):
            out = tmp / f"s{i:02d}.mp4"
            g = dados.get("gancho") if i == 0 else None
            t = textos[i] if i < len(textos) else None
            d = segmento_ia(c, out, texto=t, gancho=g, t0=t0)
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
    print(f"OK {saida} ({total:.1f}s, {len(clipes)} clipes IA)")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
