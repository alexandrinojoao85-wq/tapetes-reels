# Tapetes Lavagens · Reel diário automático

Todos os dias às **17:30 (Luanda)** este repositório:

1. vai buscar o próximo trabalho à pasta **Google Drive › Reels Instagram › Fila**;
2. monta um Reel vertical (antes → depois → cartão final com chamada para o WhatsApp);
3. envia-o ao cenário do Make **"TAPETES · Instagram · Publicar Reel diário"**, que escreve a legenda com IA, publica no @tapeteslavagens e avisa no WhatsApp.

## Como a equipa alimenta a fila

Criar **uma subpasta por trabalho** dentro de `Reels Instagram/Fila`. A ordem de publicação é alfabética, por isso comece o nome pela data:

```
Fila/
  2026-12-03 Tapete persa Kilamba/
    antes.mp4        ← vídeo ou foto do estado inicial (pode haver antes2, antes3…)
    depois.mp4       ← resultado final (pode haver depois2…)
    lavagem.mp4      ← opcional: qualquer outro clipe entra no meio
    gancho.txt       ← opcional: frase de abertura no vídeo
    legenda.txt      ← opcional: notas para a legenda (a IA escreve a legenda final)
  video-ja-editado.mp4   ← um vídeo solto na raiz é publicado tal como está (+ cartão final)
```

### Arquivo de fotos antigas ("Banco")

Uma subpasta cujo nome começa por **Banco** (ex.: `Banco 01`) é um arquivo de fotos soltas. O sistema agrupa sozinho as fotos tiradas com até 20 minutos de diferença (lê a data e hora no nome, ex.: `PHOTO-2025-05-26-17-40-30.jpg`) e faz uma publicação por grupo (até 6 fotos). GIFs e duplicados são ignorados. Como `001…` vem antes de `Banco…` na ordem alfabética, os trabalhos novos da equipa têm sempre prioridade; o arquivo preenche os dias sem material novo.

Dicas de gravação: telemóvel **na vertical**, 5–10 s por clipe, boa luz, mesmo ângulo no antes e no depois.

Os ficheiros `.txt` têm de ser texto simples (não Google Docs).

## Personalizar

- `config.json`: textos do cartão final, frases de abertura, cores, durações.
- `assets/logo.png`: logótipo (PNG com fundo transparente) — aparece no cartão final.
- `assets/musica/`: coloque músicas **sem direitos de autor** (.mp3); é escolhida uma ao acaso.

## Segredos do repositório (Settings › Secrets and variables › Actions)

| Nome | Valor |
|---|---|
| `FILA_URL` | link da pasta Fila (partilhada "qualquer pessoa com o link pode ver") |
| `MAKE_WEBHOOK` | URL do webhook do cenário de publicação |
| `MAKE_SEGREDO` | segredo combinado com o filtro do cenário |

## Testar

Actions › **Reel diário** › *Run workflow* com `simular = 1` → monta o vídeo e deixa-o para descarregar em *Artifacts*, sem publicar.

Correr localmente: `pip install -r requirements.txt` e `python scripts/editar_reel.py <pasta> saida.mp4` (precisa de FFmpeg).

## Notas

- O vídeo é alojado no ramo `media`, que é substituído todos os dias (o repositório não cresce).
- `publicados.json` guarda só um código de cada trabalho já publicado (sem nomes de clientes).
- Se a fila estiver vazia, nesse dia não se publica nada.
