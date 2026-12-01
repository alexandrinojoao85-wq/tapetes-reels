#!/usr/bin/env python3
"""
Gera música original (sem direitos de autor) e o efeito "whoosh" das transições.
Corre uma vez localmente; os ficheiros ficam em assets/musica e assets/sfx.

Estilo: pop/house leve e alegre (batida 4/4, acordes, baixo, arpejo pluck), adequado a
vídeos de limpeza/antes e depois. Cada faixa tem ~40 s e termina num fade-out.

Uso: python scripts/gerar_audio.py
"""
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100
RAIZ = Path(__file__).resolve().parent.parent
rng = np.random.default_rng(7)

NOTAS = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def freq(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def env_adsr(n, a=0.01, d=0.1, s=0.7, r=0.2):
    t = np.arange(n) / SR
    dur = n / SR
    e = np.ones(n) * s
    e[t < a] = t[t < a] / a
    m = (t >= a) & (t < a + d)
    e[m] = 1 - (1 - s) * (t[m] - a) / d
    rel = t > dur - r
    e[rel] *= np.clip((dur - t[rel]) / r, 0, 1)
    return e


def lowpass(x, corte):
    a = np.exp(-2 * np.pi * corte / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):  # um polo; suficiente para suavizar
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def lowpass_rapido(x, corte):
    # versão vetorizada aproximada (filtro IIR via convolução com exponencial curta)
    a = np.exp(-2 * np.pi * corte / SR)
    k = int(min(4000, max(8, 5 / (1 - a))))
    h = (1 - a) * a ** np.arange(k)
    return np.convolve(x, h)[: len(x)]


def saw(f, n, harm=8):
    t = np.arange(n) / SR
    s = np.zeros(n)
    for k in range(1, harm + 1):
        s += np.sin(2 * np.pi * f * k * t) / k
    return s * 0.6


def pluck(f, n):
    # Karplus-Strong
    p = max(2, int(SR / f))
    buf = rng.uniform(-1, 1, p)
    out = np.empty(n)
    for i in range(n):
        out[i] = buf[i % p]
        buf[i % p] = 0.5 * (buf[i % p] + buf[(i + 1) % p]) * 0.996
    return out


def kick(n):
    t = np.arange(n) / SR
    f = 50 + 110 * np.exp(-t * 35)
    fase = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(fase) * np.exp(-t * 9)


def clap(n):
    t = np.arange(n) / SR
    ruido = rng.normal(0, 1, n)
    ruido = ruido - lowpass_rapido(ruido, 900)
    return ruido * np.exp(-t * 22) * 0.42


def hat(n):
    t = np.arange(n) / SR
    r = rng.normal(0, 1, n)
    r = r - lowpass_rapido(r, 6000)
    return r * np.exp(-t * 60) * 0.2


def acorde(raiz, tipo):
    iv = {"maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10], "7": [0, 4, 7, 10], "add9": [0, 4, 7, 14],
          "m9": [0, 3, 7, 14], "sus2": [0, 2, 7, 12]}[tipo]
    return [raiz + i for i in iv]


def faixa(nome, tom, bpm, progressao, compassos=20, brilho=1.0):
    beat = 60 / bpm
    total = int(compassos * 4 * beat * SR)
    mix = {k: np.zeros(total + SR) for k in ("drums", "bass", "pad", "arp")}
    base = 48 + NOTAS[tom]
    sc = np.ones(total + SR)  # envelope de sidechain
    for c in range(compassos):
        raiz, tipo = progressao[c % len(progressao)]
        notas = acorde(base + raiz, tipo)
        t0 = int(c * 4 * beat * SR)
        n_comp = int(4 * beat * SR)
        intro = c < 2
        # pad (acordes)
        pad = sum(saw(freq(m + 12), n_comp, 6) + saw(freq(m + 12) * 1.004, n_comp, 6) for m in notas)
        pad = lowpass_rapido(pad, 1400 * brilho) * env_adsr(n_comp, 0.25, 0.3, 0.8, 0.35)
        mix["pad"][t0:t0 + n_comp] += pad * 0.085
        for b in range(4):
            tb = t0 + int(b * beat * SR)
            nb = int(beat * SR)
            if not intro:
                k = kick(int(0.4 * SR))
                mix["drums"][tb:tb + len(k)] += k * 0.9
                sc[tb:tb + int(0.25 * SR)] = np.minimum(sc[tb:tb + int(0.25 * SR)],
                                                        0.35 + 0.65 * np.linspace(0, 1, int(0.25 * SR)) ** 0.6)
                if b in (1, 3):
                    cl = clap(int(0.25 * SR))
                    mix["drums"][tb:tb + len(cl)] += cl
            th = tb + nb // 2
            h = hat(int(0.08 * SR))
            mix["drums"][th:th + len(h)] += h * (0.6 if intro else 1)
            # baixo: raiz em colcheias sincopadas
            if not intro:
                for sub, oit in ((0.5, 0), (0.75, 12)):
                    ts = tb + int(sub * nb)
                    nn = int(0.22 * SR)
                    f = freq(base + raiz - 12 + oit)
                    tt = np.arange(nn) / SR
                    bx = np.tanh(2.2 * np.sin(2 * np.pi * f * tt)) * env_adsr(nn, 0.005, 0.05, 0.6, 0.08)
                    mix["bass"][ts:ts + nn] += bx * 0.32
        # arpejo pluck em semicolcheias (a partir do compasso 4)
        if c >= 4:
            seq = notas + [notas[2] + 12, notas[1] + 12]
            for i in range(16):
                ti = t0 + int(i * beat / 4 * SR)
                m = seq[(i * 3) % len(seq)] + 24
                nn = int(0.35 * SR)
                p = pluck(freq(m), nn) * np.exp(-np.arange(nn) / SR * 7)
                mix["arp"][ti:ti + nn] += p * (0.22 if i % 4 == 0 else 0.15)
    pista = (mix["drums"] + mix["bass"] * sc + mix["pad"] * sc + mix["arp"] * (0.6 + 0.4 * sc))[:total]
    # eco estéreo simples no arpejo/pad para dar espaço
    d = int(beat * 0.75 * SR)
    esq = pista.copy()
    dir_ = pista.copy()
    esq[d:] += 0.18 * (mix["arp"][:total - d] + mix["pad"][:total - d])
    dir_[d // 2:] += 0.18 * (mix["arp"][:total - d // 2] + mix["pad"][:total - d // 2])
    est = np.stack([esq, dir_], axis=1)
    fade = int(3 * SR)
    est[-fade:] *= np.linspace(1, 0, fade)[:, None]
    est /= np.max(np.abs(est)) + 1e-9
    est *= 0.89
    tmp = RAIZ / f"assets/musica/{nome}.wav"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(tmp), "w") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((est * 32767).astype("<i2").tobytes())
    out = tmp.with_suffix(".m4a")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-af",
                    "acompressor=threshold=-16dB:ratio=3:attack=10:release=120,loudnorm=I=-16:TP=-2,aresample=44100,alimiter=limit=0.7:level=false",
                    "-c:a", "aac", "-b:a", "160k", str(out)], check=True)
    tmp.unlink()
    print("gerado", out)


def whoosh():
    n = int(0.6 * SR)
    t = np.arange(n) / SR
    r = rng.normal(0, 1, n)
    # varrimento de filtro: mistura de passa-baixos com cortes crescentes
    partes = [lowpass_rapido(r, fc) for fc in (300, 900, 2500, 6000)]
    peso = np.clip(t / 0.6, 0, 1)
    s = (partes[0] * (1 - peso) + partes[1] * (1 - abs(peso - 0.4)) + partes[2] * peso + partes[3] * peso ** 2)
    env = np.sin(np.pi * np.clip(t / 0.6, 0, 1)) ** 2
    s = s * env
    s /= np.max(np.abs(s)) + 1e-9
    est = np.stack([s * (1 - 0.6 * peso), s * (0.4 + 0.6 * peso)], axis=1) * 0.7
    out = RAIZ / "assets/sfx/whoosh.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "w") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((est * 32767).astype("<i2").tobytes())
    print("gerado", out)


if __name__ == "__main__":
    whoosh()
    # (raiz em semitons relativa ao tom, tipo de acorde)
    faixa("tapetes_01_fresh", "C", 118, [(0, "maj7"), (9, "m7"), (5, "maj7"), (7, "add9")])
    faixa("tapetes_02_sunny", "G", 122, [(0, "add9"), (7, "sus2"), (9, "m7"), (5, "maj7")], brilho=1.2)
    faixa("tapetes_03_smooth", "F", 110, [(0, "maj7"), (4, "m7"), (9, "m9"), (7, "7")], brilho=0.85)
