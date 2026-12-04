"""Juiz: o modelo decide só o que a triagem por código não resolveu (comentários com ``status is None``).

Cada chamada é um ``claude -p`` enxuto (assinatura do Claude Code, sem SDK da API), com o prompt pelo stdin::

    claude -p --model sonnet --effort low --output-format json --system-prompt <SISTEMA>
           --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence

- ``--system-prompt`` troca o prompt padrão do Claude Code pelo do juiz; ``--tools ""``, ``--strict-mcp-config``,
  ``--setting-sources ""`` e ``--disable-slash-commands`` tiram ferramentas, MCP, CLAUDE.md/memória e skills do
  contexto. Medido (v2.1.336, sonnet, prompt mínimo): ~27,8 mil tokens de entrada por chamada no padrão contra ~0,6 mil
  com os cortes (US$ 0,049 → US$ 0,003).
- ``--json-schema`` existe, mas custa um turno a mais (a saída estruturada é uma chamada de ferramenta): o juiz pede
  JSON no texto e confere aqui; o que faltar ou vier inválido é pedido de novo uma vez e depois vira INCERTO.
- Itens com imagem: mesma chamada com ``--tools Read --allowedTools Read`` e ``cwd=resultado/``, para o modelo abrir
  os recortes antes/depois.

Itens de texto vão em lotes (``lote`` por chamada), os com imagem em lotes de ``LOTE_IMAGEM``; os lotes rodam em
paralelo (``simultaneos``).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .estado import Estado
from .modelos import APLICADO, INCERTO, NAO_APLICADO, Comentario

LOTE_IMAGEM = 3
TIMEOUT_TEXTO = 240             # s por chamada
TIMEOUT_IMAGEM = 420
CAMPO_MAX = 2500                # caracteres de cada campo de texto que vão ao prompt (o trecho já vem recortado)
_VALIDOS = (APLICADO, NAO_APLICADO, INCERTO)

SISTEMA = """Você é o conferente de um cotejo editorial. Um revisor comentou um PDF (versão ANTES) pedindo correções; \
o diagramador entregou outro PDF (versão DEPOIS). Para cada item, decida se o pedido foi atendido.

Cada item traz: id; tipo; instrucao (o comentário do revisor, pode vir vazio); texto_marcado (o trecho do ANTES sob a \
marcação); texto_inserir (o texto novo pedido, quando há); trecho_antes (o marcado com contexto, o marcado entre ⟦ ⟧); \
trecho_depois (o trecho correspondente no DEPOIS, o que mudou entre ⟦ ⟧); mudou (se o trecho difere); e, em alguns, \
recorte_antes / recorte_depois (imagens da região).

Tipos:
- substituicao: texto_marcado deve dar lugar a texto_inserir.
- insercao: texto_inserir deve aparecer naquele ponto.
- exclusao: texto_marcado (ou a figura/bloco marcado) deve ter saído.
- palavra: a palavra indicada na instrucao deve ter saído daquele trecho (ou sido adaptada).
- realce / regiao: instrução livre sobre o trecho ou a área marcada.

Vereditos:
- "aplicado": o DEPOIS atende ao pedido. Em substituicao/insercao, pequenas diferenças de pontuação, hifenização, \
espaços, maiúsculas ou quebra de linha não contam; o texto pedido precisa estar lá e o riscado ter saído. Em instrução \
aberta ("ajustar para realidade local", "ajustar nomenclatura", "atualizar exemplo"), só quando a mudança feita \
responde ao que foi pedido.
- "nao_aplicado": o trecho não mudou; ou mudou sem relação com o pedido; ou atende só a uma parte (diga qual falta).
- "incerto": a evidência não basta para decidir (trecho_depois vazio ou truncado, instrução vazia ou ambígua, depende \
de outra parte do livro, imagem que não deu para ver).

Dizer "aplicado" quando não foi é o erro mais caro: na dúvida, responda "incerto". Julgue só pelo que está no item; \
não suponha o que não vê.

Responda apenas com JSON, sem cercas de código nem texto fora dele, uma entrada por id recebido:
{"vereditos":[{"id":"c001","status":"aplicado|nao_aplicado|incerto","categoria":"…","motivo":"…"}]}
categoria: curta e em minúsculas, por exemplo "alteração de texto", "exclusão", "inserção", "nomenclatura", \
"adaptação de conteúdo", "tradução de imagem", "ajuste visual". motivo: uma frase em português dizendo o que você viu \
no DEPOIS que sustenta o veredito."""

COM_IMAGEM = ("\n\nAlguns itens trazem recorte_antes e recorte_depois: são arquivos PNG na pasta atual. Abra cada um "
              "com a ferramenta Read antes de julgar o item (todos de uma vez, em paralelo) e não use a ferramenta "
              "para mais nada. O recorte mostra a região marcada no ANTES e a região correspondente no DEPOIS.")


def _item(c: Comentario, dir_res: Path) -> dict:
    """Só o que o juiz precisa; campos vazios ficam de fora (menos tokens)."""
    d = {"id": c.id, "tipo": c.tipo, "instrucao": c.instrucao, "texto_marcado": c.texto_marcado,
         "texto_inserir": c.texto_inserir, "trecho_antes": c.trecho_antes, "trecho_depois": c.trecho_depois}
    d = {k: (v if len(v) <= CAMPO_MAX else v[:CAMPO_MAX] + " […cortado]") for k, v in d.items() if v}
    if c.mudou is not None:
        d["mudou"] = c.mudou
    if c.tem_imagem:
        for k in ("recorte_antes", "recorte_depois"):
            rel = getattr(c, k)
            if rel and (dir_res / rel).is_file():
                d[k] = Path(rel).as_posix()
    return d


def _tem_recorte(c: Comentario, dir_res: Path) -> bool:
    return c.tem_imagem and any(r and (dir_res / r).is_file() for r in (c.recorte_antes, c.recorte_depois))


def _json_da_resposta(txt: str) -> dict:
    """O objeto JSON da resposta, mesmo com cerca de código ou uma frase em volta."""
    i, j = txt.find("{"), txt.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("resposta sem JSON")
    return json.loads(txt[i:j + 1])


def _chamar(itens: list[dict], dir_res: Path, modelo: str, esforco: str, imagem: bool) -> tuple[dict, float, str]:
    """Uma chamada ``claude -p``. Devolve ({id: veredito}, custo em US$, erro ou "")."""
    exe = shutil.which("claude")
    if not exe:
        return {}, 0.0, "comando claude não encontrado no PATH"
    argv = [exe, "-p", "--model", modelo, "--effort", esforco, "--output-format", "json",
            "--system-prompt", SISTEMA + (COM_IMAGEM if imagem else ""),
            "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence"]
    argv += ["--tools", "Read", "--allowedTools", "Read"] if imagem else ["--tools", ""]
    prompt = "Itens:\n" + json.dumps(itens, ensure_ascii=False, indent=1)
    try:
        r = subprocess.run(argv, input=prompt.encode("utf-8"), capture_output=True, cwd=dir_res,
                           timeout=TIMEOUT_IMAGEM if imagem else TIMEOUT_TEXTO)
    except subprocess.TimeoutExpired:
        return {}, 0.0, "tempo esgotado"
    except OSError as e:
        return {}, 0.0, f"{type(e).__name__}: {e}"
    saida = r.stdout.decode("utf-8", errors="replace").strip()
    try:
        env = json.loads(saida)
    except ValueError:
        return {}, 0.0, (r.stderr.decode("utf-8", errors="replace").strip() or saida or f"saída {r.returncode}")[:200]
    custo = float(env.get("total_cost_usd") or 0)
    if env.get("is_error"):
        return {}, custo, str(env.get("result") or env.get("subtype") or "erro do claude")[:200]
    try:
        vs = _json_da_resposta(str(env.get("result") or "")).get("vereditos")
    except (ValueError, AttributeError) as e:
        return {}, custo, f"JSON inválido ({e})"[:200]
    out = {}
    for v in vs if isinstance(vs, list) else []:
        if isinstance(v, dict) and v.get("status") in _VALIDOS and v.get("id"):
            out[str(v["id"])] = v
    return out, custo, ""


def _julgar_lote(n: int, lote: list[Comentario], dir_res: Path, estado: Estado | None, modelo: str, esforco: str,
                 imagem: bool) -> float:
    idl = f"j{n:03d}"
    pags = sorted({c.pagina for c in lote})
    desc = (f"{len(lote)} {'com imagem' if imagem else 'de texto'} · pág. "
            + (str(pags[0]) if len(pags) == 1 else f"{pags[0]}–{pags[-1]}"))
    if estado:
        estado.juiz_inicio(idl, desc, modelo)
    custo, faltam, erro = 0.0, list(lote), ""
    try:
        for _ in range(2):                  # a chamada e uma nova tentativa só com o que faltou
            vs, c, erro = _chamar([_item(x, dir_res) for x in faltam], dir_res, modelo, esforco, imagem)
            custo += c
            for x in faltam:
                v = vs.get(x.id)
                if v:
                    x.status, x.origem = v["status"], "juiz"
                    x.categoria = str(v.get("categoria") or "").strip()[:60]
                    x.motivo = str(v.get("motivo") or "").strip()[:500]
            faltam = [x for x in faltam if x.status is None]
            if not faltam:
                break
    except Exception as e:                  # noqa: BLE001 - um lote nunca derruba o livro
        erro = f"{type(e).__name__}: {e}"
    for x in faltam:
        x.status, x.origem = INCERTO, "juiz"
        x.motivo = "juiz falhou: " + (erro or "o modelo não devolveu veredito para este item")
    if estado:
        r = {s: sum(1 for x in lote if x.status == s) for s in _VALIDOS}
        estado.somar(julgados=len(lote))
        estado.juiz_fim(idl, custo, f"juiz {idl} ({desc}): {r[APLICADO]} aplicado, {r[NAO_APLICADO]} não aplicado, "
                                    f"{r[INCERTO]} incerto" + (f" — falha: {erro}" if faltam else ""))
    return custo


def julgar(comentarios: list[Comentario], dir_res: Path, estado: Estado | None = None, *, modelo: str = "sonnet",
           esforco: str = "low", simultaneos: int = 4, lote: int = 8) -> float:
    """Preenche status/origem/categoria/motivo dos comentários ainda sem veredito; devolve o custo em US$."""
    dir_res = Path(dir_res)
    abertos = [c for c in comentarios if c.status is None]
    if not abertos:
        return 0.0
    img = [c for c in abertos if _tem_recorte(c, dir_res)]
    txt = [c for c in abertos if not _tem_recorte(c, dir_res)]
    lote = max(1, lote)
    lotes = [(txt[i:i + lote], False) for i in range(0, len(txt), lote)]
    lotes += [(img[i:i + LOTE_IMAGEM], True) for i in range(0, len(img), LOTE_IMAGEM)]
    with ThreadPoolExecutor(max_workers=max(1, simultaneos)) as ex:
        futuros = [ex.submit(_julgar_lote, n, ls, dir_res, estado, modelo, esforco, im)
                   for n, (ls, im) in enumerate(lotes, 1)]
        return round(sum(f.result() for f in futuros), 4)
