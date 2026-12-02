"""
Conteúdo gerado: guiões das animações (IA via Make/OpenAI) e fila de vídeos IA (Higgsfield, no Make).
Usa o mesmo webhook do Make do ciclo diário (MAKE_WEBHOOK + MAKE_SEGREDO).
"""
import json
import os
import random
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CFG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))

FORMATOS = {
    "dicas": "título + 3 cenas 'ponto' (n=1..3) com dicas práticas + 1 cena 'facto' ou 'pergunta' final",
    "mitos": "título + 2 cenas 'mito' (mito vs verdade) + 1 cena 'facto'",
    "sabia_que": "título + 3 cenas 'facto' curiosas e verdadeiras + 1 cena 'pergunta'",
    "processo": "título + 4 cenas 'ponto' com os passos do nosso serviço (recolha, lavagem, secagem, entrega)",
    "faq": "título + 3 cenas 'pergunta' com perguntas que os clientes fazem e respostas curtas",
    "sinais": "título tipo 'X sinais de que…' + 3 cenas 'ponto' + 1 cena 'facto'",
}

SISTEMA = (
    "És o guionista dos Reels da Tapetes Lavagens Automática, empresa de lavagem de tapetes, sofás, colchões, "
    "cadeiras, cortinas e estofos na Centralidade do Kilamba, Luanda (Angola). Recolhemos e entregamos em casa; "
    "orçamento pelo WhatsApp (link na bio). Escreves em português de Angola, frases curtas e diretas, tom próximo. "
    "Só afirmações verdadeiras e prudentes: nada de números inventados, preços, prazos garantidos, promessas de "
    "remover 100% das manchas, nem conselhos perigosos. Inspira-te em formatos que funcionam em páginas de limpeza "
    "(ganchos fortes no início, listas, mitos vs verdades, satisfação de ver limpo), mas o texto é sempre original. "
    "Tipos de cena: titulo{texto,sub}, ponto{n,titulo,texto}, mito{mito,verdade}, facto{texto,etiqueta}, "
    "pergunta{pergunta,resposta}. Limites: título ≤ 60 caracteres, sub ≤ 40, titulo de ponto ≤ 32, textos ≤ 90. "
    "Cada cena TEM o campo \"tipo\". A primeira cena é sempre do tipo titulo. "
    "Responde só em JSON, exatamente com esta forma (exemplo): "
    "{\"gancho\": \"frase curta para a legenda\", \"cenas\": ["
    "{\"tipo\": \"titulo\", \"texto\": \"3 sinais de que o sofá precisa de lavagem\", \"sub\": \"o 3.º é o mais ignorado\"}, "
    "{\"tipo\": \"ponto\", \"n\": 1, \"titulo\": \"Cheiro a mofo\", \"texto\": \"Humidade e ácaros escondidos no estofo.\"}, "
    "{\"tipo\": \"mito\", \"mito\": \"...\", \"verdade\": \"...\"}, "
    "{\"tipo\": \"facto\", \"texto\": \"...\", \"etiqueta\": \"SABIA QUE?\"}, "
    "{\"tipo\": \"pergunta\", \"pergunta\": \"...\", \"resposta\": \"...\"}], "
    "\"notas_legenda\": \"2 frases sobre o tema para quem escrever a legenda\"}. "
    "Usa só os tipos que o formato pede; entre 4 e 6 cenas."
)


def _webhook(payload, timeout=120):
    req = urllib.request.Request(os.environ["MAKE_WEBHOOK"], data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def chamar_ia(mensagens, max_tokens=900, modelo="gpt-4o-mini"):
    pedido = json.dumps({"model": modelo, "response_format": {"type": "json_object"},
                         "max_tokens": max_tokens, "messages": mensagens})
    corpo = _webhook({"segredo": os.environ["MAKE_SEGREDO"], "acao": "avaliar", "pedido": pedido})
    res = json.loads(corpo)
    if res.get("erro"):
        raise RuntimeError("A IA não respondeu (rota avaliar do Make).")
    return res


def _tipo(c, i):
    """Deduz o tipo da cena quando a IA não o indica."""
    t = str(c.get("tipo", "")).lower().replace("í", "i")
    if t in ("titulo", "ponto", "mito", "facto", "pergunta"):
        return t
    if c.get("mito") and c.get("verdade"):
        return "mito"
    if c.get("pergunta") and c.get("resposta"):
        return "pergunta"
    if c.get("titulo") and (c.get("texto") or c.get("n")):
        return "ponto"
    if i == 0 and c.get("texto") and len(str(c["texto"])) <= 60:
        return "titulo"
    return "facto"


def _valida(cenas, titulo_reserva=""):
    req = {"titulo": ["texto"], "ponto": ["titulo"], "mito": ["mito", "verdade"],
           "facto": ["texto"], "pergunta": ["pergunta", "resposta"]}
    ok = []
    for i, c in enumerate(cenas or []):
        if not isinstance(c, dict):
            continue
        c = dict(c, tipo=_tipo(c, i))
        if c["tipo"] == "facto" and not c.get("texto"):
            c["texto"] = c.get("titulo", "")
        if all(str(c.get(k, "")).strip() for k in req[c["tipo"]]):
            ok.append(c)
    if ok and ok[0]["tipo"] != "titulo" and titulo_reserva:
        ok.insert(0, {"tipo": "titulo", "texto": titulo_reserva[:60]})
    n = 0
    for c in ok:
        if c["tipo"] == "ponto":
            n += 1
            c["n"] = n
    return ok[:6]


def escolher_tema(usados):
    temas = CFG.get("temas_animacao", [])
    livres = [t for t in temas if t not in usados[-len(temas) // 2:]] or temas
    return random.choice(livres)


def gerar_guiao(usados):
    """Devolve (tema, guião). Se a IA falhar, usa um guião de reserva fixo."""
    tema = escolher_tema(usados)
    formato = random.choice(list(FORMATOS))
    pedido = (f"Tema: {tema}\nFormato: {formato} — {FORMATOS[formato]}.\n"
              "A última cena deve levar o cliente a querer pedir orçamento (sem preços).")
    for _ in range(2):
        try:
            res = chamar_ia([{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido}],
                            modelo="gpt-4o")
            cenas = _valida(res.get("cenas"), res.get("titulo") or res.get("gancho") or tema)
            if len(cenas) >= 3 and cenas[0]["tipo"] == "titulo":
                return tema, {"formato": formato, "cenas": cenas, "gancho": res.get("gancho", ""),
                              "notas_legenda": res.get("notas_legenda", "")}
        except Exception as e:
            print(f"Guião por IA falhou: {e}")
    return tema, json.loads((RAIZ / "assets/guiao_reserva.json").read_text(encoding="utf-8"))


def proximo_ia():
    """Pede ao Make o próximo vídeo IA pendente (e marca-o como usado). None se a fila estiver vazia."""
    try:
        corpo = _webhook({"segredo": os.environ["MAKE_SEGREDO"], "acao": "proximo_ia"}, timeout=60)
        res = json.loads(corpo)
    except Exception as e:
        print(f"Fila IA vazia ou indisponível: {e}")
        return None
    dados = res.get("dados") or {}
    if isinstance(dados, str):
        dados = json.loads(dados)
    if not dados.get("clips"):
        return None
    dados["estilo"] = res.get("estilo", "")
    dados["key"] = res.get("key", "")
    return dados


def descarregar(url, destino):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180) as r, open(destino, "wb") as f:
        f.write(r.read())
