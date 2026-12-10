"""Agente CURADOR: acha lives/vídeos novos dos canais monitorados, escolhe os que valem
virar corte e dispara o pipeline neles (agente="curador", off-pipeline, roda 1x/dia).

Uso: uv run py scripts/13_curador.py [--dry-run] [--sem-pipeline] [--forcar]
     uv run py scripts/13_curador.py --processar=<video_id>
     uv run py scripts/13_curador.py --link=<URL do YouTube>

  --dry-run       só lista, filtra e mostra o estoque (sem LLM, sem baixar)
  --sem-pipeline  avalia e põe na fila, mas não baixa nem processa
  --forcar        processa 1 vídeo da fila mesmo com estoque cheio (vale nos dois modos)
  --processar=ID  o Gu escolheu a sugestão no painel (botão Processar): marca como pedida e
                  processa (uma de cada vez). Com outra rodada no meio, sai (75) e ela
                  processa o pedido antes de terminar.
  --link=URL      o Gu colou um link no painel ("Processar link"): lê o vídeo (yt-dlp, $0),
                  cria a sugestão com origem "manual" e entra na MESMA fila do --processar
                  (mesma trava, mesmo orçamento por live). O vídeo fica com origem "manual"
                  no banco, pro Analista comparar com os escolhidos pelo Curador.

Modo (config/canais.json → curador_modo):
  "sugerir" (padrão desde 29/10/2026, decisão do Gu): a rodada lê, avalia e prioriza, mas NÃO
     baixa nem processa: grava as sugestões no banco (tabela sugestoes) e o Gu escolhe no
     painel. Estoque abaixo do mínimo vira alerta ("escolha uma sugestão"). Rede de segurança:
     sem nenhum longo agendado pra amanhã nem pronto pra publicar, processa sozinho a sugestão
     de maior prioridade e avisa no painel (evento curador_rede). Modo evento não processa
     sozinho (só prioriza o tema).
  "automatico": o fluxo abaixo (processa quando o estoque cai).

Fluxo:
  1. Lê config/canais.json e lista as abas streams + videos de cada canal (yt-dlp, flat,
     data aproximada). Filtro grátis: idade <= dias, duração entre duracao_min e
     duracao_max, sem live em andamento, sem vídeo já visto (inputs/*.url, banco ou
     state/curadoria.json).
  2. Busca título original (pt) e data exata dos que passaram e manda pro Claude
     (claude-opus-5-5, effort low, ~US$ 0,02-0,05/rodada): vale a pena? prioridade? motivo?
     Junto vão os temas dos vídeos antigos do canal em alta na semana (17_analytics, tabela
     em_alta): live nova sobre um deles ganha +2 de prioridade.
  3. Todo vídeo que vale entra na FILA (state/curadoria.json). Só processa quando a
     COBERTURA do canal cai abaixo de estoque.dias_minimos (config): dias cobertos = de
     hoje até o último longo agendado no canal + longos aprovados / longos_por_dia
     ("canal coberto até DD/MM"). Shorts não entram na conta.
     Aí processa 1 vídeo só, o de maior prioridade (empate: o mais recente):
     01_baixar → pipeline.py --polir → 11_revisor → 10_shorts (aprovados) → publicacao.txt
     → 09_upload (longos aprovados) → 09_upload todos --shorts.
     Shorts só com config/upload.json → auditoria_aprovada true (antes disso ninguém posta).
     O agendamento no fim (09) só com auditoria_aprovada E agendar_no_processar true
     (config/upload.json; 10/11/2026). Cota/falha no 09 vira aviso, não falha do vídeo.
     ~US$ 0,65 por vídeo. Fila com mais de DIAS_ARQUIVAR dias expira.
     Thumb colagem (config/thumb.json): "teste" roda o 07b_colagem no fim, em thumbs/colagem/
     (~US$ 0,15/vídeo, não mexe nas thumbs que sobem); "padrao" roda com --aplicar antes do revisor;
     "ab" roda com --ab antes do revisor (a = template, b/c = colagem, pro "Testar e comparar").
     "pausada" (desde 26/10/2026) = desligada. O "Testar e comparar" agora é da clássica
     (config/thumb.json → modo: "ab", feito pelo 07 dentro do pipeline).
  Modo evento (config/canais.json → modo_evento, ex.: 2º turno): até modo_evento_ate
     processa 1 vídeo por rodada MESMO com o canal coberto, só da fila a partir de
     modo_evento_desde, e o Claude prioriza modo_evento_tema. Depois do "ate" desliga sozinho.
  3b. JÁ CORTADO? (config/canais.json → canais_corte, os canais de corte grandes do
     ecossistema): lista os vídeos recentes de cada um com o yt-dlp (NUNCA a API do YouTube:
     os projetos Google declaram que não acessam dados de outros canais) e procura na
     descrição deles o link da live. Vídeo da fila que já tem corte publicado ganha
     `cortado_por` ("Canal X (2)", aparece no painel) e perde PENALIDADE_CORTADO de prioridade;
     o que ninguém cortou ainda passa na frente. Refeito a cada rodada pra fila inteira (corte
     sai dias depois da live). A descrição de cada corte é lida 1 vez só (cache em
     state/cortes_terceiros.json). Sem canais_corte: não confere (cortado_por fica vazio).
     Corte SEM link na descrição (alguns canais não creditam com link): compara o título dele
     com o da live (palavras-chave em comum, publicado até DIAS_TALVEZ dias depois) →
     `talvez_cortado_por` ("possivelmente já cortado", pelo título), que perde só
     PENALIDADE_TALVEZ. Com link vale o link.
  Fontes de terceiros (canais com "terceiros": true, ex.: Flow, Inteligência Ltda): só entra
     episódio com alguém do grupo no título (NOMES_GRUPO, filtro grátis antes do Claude); a
     sugestão sai com `risco` = RISCO_TERCEIROS (painel e resumo) e NUNCA é processada sozinha
     (rede de segurança, modo automático, modo evento, --forcar): só pelo Processar do Gu.
  4. Resumo em state/curador_resumo.md (cortes prontos pra publicar, recusados com motivo,
     avisos) e decisões em state/curadoria.json. Tudo também vira evento no painel.

Canal com zoom no config: o zoom é copiado pro config/zoom.json do stem novo (como o
calibrar_zoom --salvar). Canal sem zoom: processa sem e o resumo pede pra calibrar.
"""
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

import _custo
import _politica
from _eventos import (evento, upsert_video, conectar, em_alta_atual, termos_semana,
                      gravar_sugestao, listar_sugestoes, pedir_sugestao)
from _paths import auditoria_aprovada, curador_modo, modo_evento
from sincronizar_estado import DIAS_ARQUIVAR    # janela do conteúdo antigo (15 dias)

ROOT = Path(__file__).parent.parent
SCRIPTS = Path(__file__).parent
CONFIG = ROOT / "config" / "canais.json"
ZOOM_JSON = ROOT / "config" / "zoom.json"
INPUTS = ROOT / "inputs"
OUTPUTS = ROOT / "outputs"
ESTADO = ROOT / "state" / "curadoria.json"
RESUMO = ROOT / "state" / "curador_resumo.md"
TRAVA = ROOT / "state" / "curador.lock"
TRAVA_HORAS = 12             # rodada mais velha que isso = morreu no meio: libera
SAIDA_TRAVADO = 75           # outra rodada em andamento (o curador_oculto não acusa falha)
PROGRESSO = ROOT / "state" / "curador_progresso.json"   # painel: "rodando desde 17:00 — etapa X"
MAX_TENTATIVAS = 3           # falhou antes de baixar: volta pra fila até isso, depois desiste
ESPERA_OCUPADO_MIN = 30      # outro processamento rodando: espera até isso, depois pula
CHECA_OCUPADO_S = 60
CORTES_CACHE = ROOT / "state" / "cortes_terceiros.json"   # {id do corte: {canal, fontes}}
PENALIDADE_CORTADO = 3       # live que um canal de corte grande já cortou: perde isso de prioridade
PENALIDADE_TALVEZ = 1        # "possivelmente já cortado" (pelo título, corte sem link): perde menos
DIAS_TALVEZ = 10             # corte pelo título só conta se saiu até isso depois da live
MIN_PALAVRAS_TALVEZ = 2      # palavras-chave em comum entre o título do corte e o da live
RISCO_TERCEIROS = "fonte de terceiros: risco de reivindicação de direitos"
# fonte de terceiros só vale com alguém do grupo no título (normalizado, sem acento)
NOMES_GRUPO = ("renan santos", "arthur do val", "mamae falei", "mamaefalei", "kim kataguiri",
               "guto zacarias", "amanda vettorazzo", "mbl", "movimento brasil livre", "partido missao")
# palavras que não dizem o ASSUNTO (nomes do grupo, formato de live/corte) ficam fora da comparação
PALAVRAS_GENERICAS = {
    "renan", "santos", "arthur", "kataguiri", "guto", "zacarias", "amanda", "vettorazzo",
    "mamae", "falei", "mamaefalei", "missao", "plantao", "analises", "renais", "live", "ao", "vivo",
    "debate", "podcast", "cortes", "corte", "news", "flow", "inteligencia", "ltda", "parte",
    "sobre", "para", "pela", "pelo", "como", "quem", "qual", "quando", "porque", "isso", "esta",
    "esse", "essa", "mais", "muito", "agora", "ainda", "depois", "contra", "todos", "tudo", "nada",
    "detona", "urgente", "explica", "fala", "diz", "responde", "brasil", "video",
    # nomes e temas que aparecem em quase todo título político (dariam match em tudo)
    "flavio", "bolsonaro", "lula", "eleicao", "eleicoes", "turno", "segundo", "presidente",
    "governo", "direita", "esquerda", "petista", "bolsonarista", "trump", "vitoria"}
PRIORIDADE_EVENTO = 6        # modo evento: abaixo disso não fura o estoque (previsão velha)
MAX_TEMAS_ALTA = 5           # temas dos vídeos antigos em alta (17_analytics) no pedido ao Claude
MAX_TEMA_ALTA = 80

MODELO = "claude-opus-5-5"
CUSTO_POR_VIDEO = 0.65                 # segmentação + polimento + revisor, só pra estimativa
AO_VIVO = {"is_live", "is_upcoming"}

SCHEMA = {
    "type": "object",
    "properties": {
        "avaliacoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "vale": {"type": "boolean"},
                    "prioridade": {"type": "integer"},
                    "motivo": {"type": "string"},
                },
                "required": ["id", "vale", "prioridade", "motivo"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["avaliacoes"],
    "additionalProperties": False,
}

SISTEMA = f"""Você é o curador do canal "Missão em Cortes", que publica cortes de 3-30 min \
de lives, entrevistas e debates do Partido Missão (legenda 14, direita liberal, ligado ao \
MBL): Renan Santos, Kim Kataguiri, Arthur do Val, Guto Zacarias e Amanda Vettorazzo.

Você recebe vídeos novos dos canais monitorados e decide quais valem virar cortes.

{_politica.CRITERIO}

O ASSUNTO decide, não o formato: live, entrevista, podcast ou participação em outro canal só \
valem se o título ou a descrição apontam esse tipo de tema político. Podcast de variedades, \
bate-papo de comportamento ou convidado que não é da política (humorista, influenciador, \
atleta) não vale, mesmo com o Arthur do Val ou o Renan Santos apresentando. Na dúvida, \
vale = false: uma live errada custa US$ 2-3 de API e vira cortes que o público não quer.

Vale (prioridade alta) quando:
- uma dessas figuras fala bastante sobre esse tipo de tema
- o tema é quente agora (rende cliques nos próximos dias)
- tem cara de render blocos de 3-30 min, cada um com um assunto político que se sustenta sozinho
- é entrevista ou participação em outro canal SOBRE política: os canais de corte grandes \
costumam cortar só as lives principais, e é no que eles não cortam que o nosso canal tem espaço

Fonte de terceiros (canal marcado "terceiros", ex.: Flow, Inteligência Ltda): só vale se \
alguém do grupo (Renan Santos, Arthur do Val, Kim Kataguiri, Guto Zacarias, Amanda Vettorazzo, \
MBL/Missão) é convidado ou participa de verdade do episódio; senão, vale = false.

Não vale quando:
- jingle, paródia, trailer, aviso, corte já editado, compilação ou reprise
- o assunto é fora de política (jogos, religião pessoal, entretenimento, futebol, \
relacionamento, história de vida do convidado), é teoria/ideologia abstrata, ou a figura do \
partido quase não fala
- é o mesmo conteúdo de outro vídeo da lista (fique com o mais completo)

prioridade: 1 a 10 (10 = processar primeiro). motivo: uma frase curta em português, \
específica (cite o tema/quem fala), que aparece no painel pro dono do canal.
Avalie TODOS os ids recebidos, um item por id."""


# --- config, estado e trava -------------------------------------------------------------

def carregar_config() -> dict:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    for chave, padrao in (("dias", 3), ("duracao_min", 20), ("duracao_max", 240),
                          ("por_canal", 8), ("canais_corte", []), ("cortes_por_canal", 30)):
        cfg.setdefault(chave, padrao)
    cfg["estoque"] = {"dias_minimos": 2, "longos_por_dia": 1, "shorts_por_dia": 2,
                      **cfg.get("estoque", {})}
    return cfg


def ler_estado() -> dict:
    """{video_id: {decisao: escolhido|recusado|fila|falhou|sem_politica, motivo, titulo, canal, ...}}
    sem_politica = parou no portão de política (_politica, antes do 03): não volta pra fila."""
    try:
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def gravar_estado(estado: dict) -> None:
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


def pegar_trava() -> bool:
    """Evita duas rodadas ao mesmo tempo (o agendador do Windows + uma manual)."""
    TRAVA.parent.mkdir(parents=True, exist_ok=True)
    if TRAVA.exists():
        idade = datetime.now() - datetime.fromtimestamp(TRAVA.stat().st_mtime)
        if idade < timedelta(hours=TRAVA_HORAS):
            return False
        TRAVA.unlink(missing_ok=True)               # rodada que morreu no meio
    try:                                            # O_EXCL: criação atômica
        fd = os.open(TRAVA, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n")
    return True


def soltar_trava() -> None:
    TRAVA.unlink(missing_ok=True)


# --- progresso (painel) -------------------------------------------------------------------

def ler_progresso() -> dict:
    try:
        dados = json.loads(PROGRESSO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def gravar_progresso(dados: dict) -> None:
    """Best-effort e atômico (o painel lê a cada 10s): falha vira aviso, nunca derruba a rodada."""
    try:
        PROGRESSO.parent.mkdir(parents=True, exist_ok=True)
        tmp = PROGRESSO.with_suffix(".tmp")
        tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, PROGRESSO)
    except OSError as e:
        print(f"[aviso] painel: não gravei o progresso ({e})", file=sys.stderr)


def marcar_etapa(etapa: str, *, stem: str | None = None, inicio: bool = False) -> None:
    """O que a rodada está fazendo agora. `stem` fica até a próxima troca (o painel junta a
    etapa do pipeline daquele vídeo)."""
    agora = datetime.now().isoformat(timespec="seconds")
    dados = {} if inicio else ler_progresso()
    dados.setdefault("desde", agora)
    dados.update(rodando=True, pid=os.getpid(), etapa=etapa, atualizado=agora)
    if stem is not None:
        dados["stem"] = stem
    gravar_progresso(dados)


def encerrar_progresso(codigo: int | None) -> None:
    dados = ler_progresso()
    dados.update(rodando=False, fim=datetime.now().isoformat(timespec="seconds"), codigo=codigo)
    gravar_progresso(dados)


# --- o que já foi visto -------------------------------------------------------------------

ID_RE = re.compile(r"(?:v=|youtu\.be/|/live/|/shorts/)([\w-]{11})(?![\w-])")


def id_do_url(url: str) -> str | None:
    m = ID_RE.search(url or "")
    return m.group(1) if m else None


def ids_ja_processados() -> set[str]:
    """Vídeos que já viraram stem: inputs/*.url + fonte_url no banco."""
    ids = {id_do_url(p.read_text(encoding="utf-8")) for p in INPUTS.glob("*.url")}
    try:
        con = conectar()
        try:
            ids |= {id_do_url(r["fonte_url"]) for r in con.execute(
                "SELECT fonte_url FROM videos WHERE fonte_url IS NOT NULL")}
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001 — banco é best-effort
        print(f"[aviso] não li o banco ({e}); uso só os inputs/*.url", file=sys.stderr)
    return ids - {None}


STATUS_PRONTO = ("aprovado", "agendado", "publicado")   # bloco que já passou do revisor


def reconciliar_falhas() -> list[str]:
    """Sugestão 'falhou' cuja live o Gu terminou na mão (algum bloco aprovado/agendado/
    publicado) vira 'processada'. Sem isso ela fica 'falhou' no painel pra sempre."""
    feitas = []
    for s in listar_sugestoes(["falhou"]):
        if not s.get("stem"):
            continue
        try:
            con = conectar()
            try:
                n = con.execute(
                    f"SELECT COUNT(*) FROM blocos WHERE stem = ? AND status IN "
                    f"({', '.join('?' * len(STATUS_PRONTO))})", (s["stem"], *STATUS_PRONTO)
                ).fetchone()[0]
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001 — banco é best-effort: fica pra próxima rodada
            print(f"[aviso] não conferi {s['stem']} ({e})", file=sys.stderr)
            continue
        if n:
            gravar_sugestao(s["video_id"], status="processada",
                            mensagem=f"terminado na mão: {n} corte(s) pronto(s)")
            feitas.append(s["video_id"])
    return feitas


# --- listagem (yt-dlp) ------------------------------------------------------------------

class _Mudo:
    """yt-dlp imprime ERROR no stderr mesmo com quiet; o Curador trata os erros ele mesmo."""
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _ydl(opcoes: dict):
    import yt_dlp
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                             "logger": _Mudo(), **opcoes})


def listar_canal(canal: dict, n: int) -> list[dict]:
    """Itens recentes das abas streams + videos (flat: rápido, data aproximada).
    Aba que não existe no canal (ex: TV do MBL não tem 'videos') é ignorada."""
    opcoes = {"extract_flat": "in_playlist", "playlistend": n,
              # data aproximada ("2 days ago") só funciona com a página em inglês
              "extractor_args": {"youtubetab": {"approximate_date": [""]}}}
    itens = []
    for aba in ("streams", "videos"):
        try:
            info = _ydl(opcoes).extract_info(f"{canal['url'].rstrip('/')}/{aba}", download=False)
        except Exception as e:  # noqa: BLE001 — yt-dlp levanta DownloadError genérico
            if "does not have" not in str(e):
                print(f"   [aviso] {canal['nome']}/{aba}: {e}")
            continue
        for e in info.get("entries") or []:
            if not e or not e.get("id"):
                continue
            ts = e.get("timestamp")
            itens.append({
                "id": e["id"], "url": f"https://www.youtube.com/watch?v={e['id']}",
                "titulo": e.get("title") or "", "duracao_s": e.get("duration") or 0,
                "data": date.fromtimestamp(ts).isoformat() if ts else None,
                "live_status": e.get("live_status"), "canal": canal["nome"],
                "prefixo": canal["prefixo"], "zoom": canal.get("zoom"),
                **({"terceiros": True} if canal.get("terceiros") else {}),
            })
    return itens


def detalhar(item: dict) -> dict:
    """Título original (pt), data exata e começo da descrição de UM vídeo (~3s)."""
    try:
        info = _ydl({"extractor_args": {"youtube": {"lang": ["pt"]}}}).extract_info(
            item["url"], download=False)
    except Exception as e:  # noqa: BLE001
        print(f"   [aviso] não detalhei {item['id']}: {e}")
        return item
    up = info.get("upload_date")
    return {**item, "titulo": info.get("title") or item["titulo"],
            "duracao_s": info.get("duration") or item["duracao_s"],
            "data": f"{up[:4]}-{up[4:6]}-{up[6:]}" if up else item["data"],
            "live_status": info.get("live_status") or item["live_status"],
            "descricao": (info.get("description") or "")[:300]}


def motivo_filtro(item: dict, cfg: dict, hoje: date, vistos: set[str]) -> str | None:
    """Por que o item fica de fora sem nem ir pro LLM (None = passa)."""
    if item["id"] in vistos:
        return "já processado"
    if item.get("live_status") in AO_VIVO:
        return "ao vivo/agendado (volta amanhã)"
    minutos = (item.get("duracao_s") or 0) / 60
    if minutos < cfg["duracao_min"]:
        return f"curto ({minutos:.0f} min)"
    if minutos > cfg["duracao_max"]:
        return f"longo demais ({minutos:.0f} min)"
    if item.get("data") and (hoje - date.fromisoformat(item["data"])).days > cfg["dias"]:
        return f"antigo ({item['data']})"
    if item.get("terceiros") and not tem_grupo(item.get("titulo") or ""):
        return "fonte de terceiros sem ninguém do grupo no título"
    return None


def _normal(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def tem_grupo(titulo: str) -> bool:
    """Alguém do grupo (NOMES_GRUPO) aparece no título? Palavra inteira, sem acento."""
    t = f" {_normal(titulo)} "
    return any(f" {nome} " in t for nome in NOMES_GRUPO)


# --- já cortado pelos canais de corte grandes (yt-dlp) -----------------------------------

def listar_cortes(canal: dict, n: int) -> list[str]:
    """Ids dos `n` vídeos mais recentes da aba videos de um canal de corte (flat, rápido)."""
    info = _ydl({"extract_flat": "in_playlist", "playlistend": n}).extract_info(
        f"{canal['url'].rstrip('/')}/videos", download=False)
    return [e["id"] for e in info.get("entries") or [] if e and e.get("id")]


def fontes_do_corte(vid: str) -> dict:
    """{fontes: ids de vídeo citados na descrição de um corte (o crédito da live), titulo,
    data (AAAA-MM-DD)}: título e data servem pros cortes sem link (comparação pelo título)."""
    info = _ydl({"extractor_args": {"youtube": {"lang": ["pt"]}}}).extract_info(
        f"https://www.youtube.com/watch?v={vid}", download=False)
    up = info.get("upload_date")
    return {"fontes": sorted({m.group(1) for m in ID_RE.finditer(info.get("description") or "")}
                             - {vid}),
            "titulo": info.get("title") or "", "data": f"{up[:4]}-{up[4:6]}-{up[6:]}" if up else None}


def cortes_publicados(canais: list[dict], n: int, listar=listar_cortes,
                      fontes=fontes_do_corte) -> dict[str, dict[str, int]]:
    """{id da live: {canal de corte: quantos cortes}} pelos `n` vídeos recentes de cada canal.
    A descrição de cada corte é lida 1 vez só (CORTES_CACHE); corte que saiu da listagem sai
    do cache. Canal que falha na listagem conta com os cortes dele que já estavam no cache;
    se nenhum canal listar, levanta erro (a marcação da rodada anterior fica como estava)."""
    try:
        cache = json.loads(CORTES_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    novo, achados, falhas = {}, {}, []
    for canal in canais:
        try:
            ids = listar(canal, n)
        except Exception as e:  # noqa: BLE001 — yt-dlp levanta DownloadError genérico
            print(f"   [aviso] não listei o canal de corte {canal['nome']}: {e}")
            falhas.append(canal["nome"])
            ids = [vid for vid, c in cache.items() if c.get("canal") == canal["nome"]]
        for vid in ids:
            # corte sem link lido antes de guardar o título (cache de 31/10): lê de novo 1 vez
            sem_titulo = vid in cache and not cache[vid]["fontes"] and "titulo" not in cache[vid]
            if vid not in cache or sem_titulo:
                try:
                    r = fontes(vid)
                    cache[vid] = {"canal": canal["nome"], **(r if isinstance(r, dict) else {"fontes": r})}
                except Exception as e:  # noqa: BLE001 — tenta de novo na próxima rodada
                    print(f"   [aviso] não li a descrição do corte {vid}: {e}")
                    continue
            novo[vid] = cache[vid]
            for fonte in cache[vid]["fontes"]:
                por_canal = achados.setdefault(fonte, {})
                por_canal[canal["nome"]] = por_canal.get(canal["nome"], 0) + 1
    if canais and len(falhas) == len(canais):
        raise RuntimeError(f"nenhum canal de corte listou ({', '.join(falhas)})")
    CORTES_CACHE.parent.mkdir(parents=True, exist_ok=True)
    CORTES_CACHE.write_text(json.dumps(novo, ensure_ascii=False, indent=1), encoding="utf-8")
    return achados


def cortes_sem_link() -> list[dict]:
    """[{canal, titulo, data}] dos cortes do cache que não citam a live com link."""
    try:
        cache = json.loads(CORTES_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [c for c in cache.values() if not c.get("fontes") and c.get("titulo")]


def palavras_chave(titulo: str) -> set[str]:
    """Palavras do título que dizem o assunto: 4+ letras, sem as genéricas."""
    return {p for p in _normal(titulo).split() if len(p) >= 4 and p not in PALAVRAS_GENERICAS}


def talvez_cortado(live: dict, cortes: list[dict]) -> dict[str, int]:
    """{canal: quantos} dos cortes sem link que PARECEM da live: MIN_PALAVRAS_TALVEZ
    palavras-chave em comum e publicados de 0 a DIAS_TALVEZ dias depois dela (sem data = não conta)."""
    chave, saida = palavras_chave(live.get("titulo") or ""), {}
    if not chave or not live.get("data"):
        return saida
    dia = date.fromisoformat(live["data"])
    for c in cortes:
        if not c.get("data") or not 0 <= (date.fromisoformat(c["data"]) - dia).days <= DIAS_TALVEZ:
            continue
        if len(chave & palavras_chave(c["titulo"])) >= MIN_PALAVRAS_TALVEZ:
            saida[c["canal"]] = saida.get(c["canal"], 0) + 1
    return saida


def _lista(por_canal: dict[str, int]) -> str:
    return ", ".join(f"{c} ({k})" for c, k in sorted(por_canal.items()))


def marcar_cortados(estado: dict, achados: dict[str, dict[str, int]],
                    sem_link: list[dict] = ()) -> list[str]:
    """Marca cada vídeo da fila e ajusta a prioridade a partir da do Claude (guardada em
    prioridade_llm; quem deixou de aparecer volta pra ela, mín. 1):
      - `cortado_por` (corte com link da live): perde PENALIDADE_CORTADO;
      - senão, `talvez_cortado_por` (corte sem link que parece da live pelo título): perde
        PENALIDADE_TALVEZ.
    Devolve os ids cortados (com link)."""
    cortados = []
    for vid, v in estado.items():
        if v.get("decisao") != "fila":
            continue
        base = v.setdefault("prioridade_llm", v.get("prioridade", 0))
        por_canal = achados.get(vid) or {}
        talvez = {} if por_canal else talvez_cortado(v, list(sem_link))
        v["cortado_por"], v["talvez_cortado_por"] = _lista(por_canal), _lista(talvez)
        penalidade = PENALIDADE_CORTADO if por_canal else PENALIDADE_TALVEZ if talvez else 0
        v["prioridade"] = max(1, base - penalidade) if penalidade else base
        if por_canal:
            cortados.append(vid)
    return cortados


# --- escolha (LLM) ------------------------------------------------------------------------

def montar_pedido(itens: list[dict], evento: dict | None = None,
                  em_alta: list[dict] | None = None) -> str:
    linhas = [f"Hoje é {date.today():%d/%m/%Y}."]
    if evento:
        linhas.append(f"MODO EVENTO até {evento['ate']:%d/%m}: prioridade 9-10 para {evento['tema']}. "
                      "Previsão ou análise de antes do resultado envelhece: prioridade baixa.")
    if em_alta:
        temas = "; ".join(x["tema"][:MAX_TEMA_ALTA] for x in em_alta[:MAX_TEMAS_ALTA])
        linhas.append(f"TEMAS EM ALTA no nosso canal (vídeos antigos voltaram a crescer na última "
                      f"semana): {temas}. Vídeo novo sobre um desses temas, com a figura do partido "
                      "falando bastante, ganha +2 de prioridade (máx. 10) e o motivo cita o tema.")
    linhas.append("Vídeos novos:")
    for x in itens:
        linhas.append(f"- id={x['id']} | canal: {x['canal']}"
                      + (" (terceiros)" if x.get("terceiros") else "")
                      + f" | {x['data'] or '?'} | "
                      f"{x['duracao_s'] // 60} min | título: {x['titulo']}"
                      + (f" | descrição: {x['descricao']!r}" if x.get("descricao") else ""))
    return "\n".join(linhas)


def avaliar(client, itens: list[dict], evento: dict | None = None,
            em_alta: list[dict] | None = None) -> tuple[dict[str, dict], tuple[int, int, float]]:
    """({id: {vale, prioridade, motivo}}, (tokens_in, tokens_out, custo))."""
    resp = client.beta.messages.create(
        model=MODELO,
        max_tokens=8000,
        system=SISTEMA,
        messages=[{"role": "user", "content": montar_pedido(itens, evento, em_alta)}],
        output_config={"effort": "low",
                       "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        extra_body={"fallbacks": "default"},
    )
    u = _custo.uso(resp, MODELO)
    custo = (u["tokens_in"], u["tokens_out"], u["custo_usd"])
    if resp.stop_reason == "refusal":
        return {}, custo
    texto = next((b.text for b in resp.content if b.type == "text"), None)
    if texto is None:
        raise ValueError(f"resposta sem texto (stop_reason={resp.stop_reason})")
    ids = {x["id"] for x in itens}
    return {a["id"]: a for a in json.loads(texto)["avaliacoes"] if a["id"] in ids}, custo


# --- estoque ------------------------------------------------------------------------------

def _data_pasta(nome: str) -> date | None:
    try:
        return date.fromisoformat(nome[:10])
    except ValueError:
        return None


def ler_shorts(pasta: Path) -> dict:
    try:
        dados = json.loads((pasta / "shorts" / "shorts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in dados.items() if isinstance(v, dict)} if isinstance(dados, dict) else {}


def calcular_estoque(cfg: dict, hoje: date | None = None) -> dict:
    """Dias de canal COBERTO (_cobertura.cobertura, a mesma conta do painel): de hoje até o
    último longo agendado no canal e mais os prontos pra publicar, a longos_por_dia por
    dia. coberto_ate = o último dia com vídeo garantido. Pronto = bloco 'aprovado' (coluna "Pronto para publicar") de live dos
    últimos DIAS_ARQUIVAR dias. Shorts (short_NN de bloco aprovado/agendado/publicado, não
    postado nem arquivado) só aparecem no resumo: não entram nos dias."""
    from _cobertura import cobertura
    hoje = hoje or date.today()
    try:
        con = conectar()
        try:
            linhas = [dict(r) for r in con.execute(
                "SELECT b.stem, b.bloco_id, b.status, v.pasta FROM blocos b "
                "LEFT JOIN videos v ON v.stem = b.stem "
                "WHERE b.status IN ('aprovado', 'agendado', 'publicado')")]
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001 — banco é best-effort
        print(f"[aviso] não li o estoque no banco ({e}): considerando vazio", file=sys.stderr)
        linhas = []
    longos = shorts = 0
    cache: dict[Path, dict] = {}
    for r in linhas:
        pasta = OUTPUTS / r["pasta"] if r["pasta"] else \
            next(iter(sorted(OUTPUTS.glob(f"*_{r['stem']}"))), None)
        data = _data_pasta(pasta.name) if pasta else None
        if data is None or (hoje - data).days > DIAS_ARQUIVAR:
            continue
        if r["status"] == "aprovado":
            longos += 1
        if pasta not in cache:
            cache[pasta] = ler_shorts(pasta)
        sh = cache[pasta].get(f"{r['bloco_id']:02d}")
        if sh and sh.get("arquivo") and not sh.get("postado") and not sh.get("arquivado") and \
                (pasta / "shorts" / sh["arquivo"]).exists():
            shorts += 1
    return {"longos": longos, "shorts": shorts,
            **cobertura(longos, cfg["estoque"]["longos_por_dia"], hoje)}


def _texto_estoque(est: dict) -> str:
    ate = est.get("coberto_ate")
    cobertura = f"canal coberto até {ate:%d/%m}" if ate else "nada agendado nem pronto"
    return (f"{cobertura} = {est['dias']:.1f} dia(s) ({est.get('dias_agendados', 0)} dia(s) já "
            f"agendado(s) + {est['longos']} longo(s) pronto(s); {est['shorts']} Short(s) à parte)")


# --- processamento ------------------------------------------------------------------------

def _slug(texto: str, max_palavras: int = 5, max_chars: int = 40) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    palavras = re.findall(r"[a-z0-9]+", sem_acento.lower())
    palavras = [p for p in palavras if len(p) > 2 or p.isdigit()][:max_palavras]
    return "_".join(palavras)[:max_chars].rstrip("_") or "video"


def montar_stem(prefixo: str, titulo: str, reservados: set[str] = frozenset()) -> str:
    """renan_possivel_que_lula_vire; colisão com inputs/outputs ou com outro escolhido
    da mesma rodada (reservados) ganha _2, _3..."""
    base = f"{prefixo}_{_slug(titulo)}"
    stem, n = base, 2
    while stem in reservados or (INPUTS / f"{stem}.mp4").exists() or any(OUTPUTS.glob(f"*_{stem}")):
        stem, n = f"{base}_{n}", n + 1
    return stem


def cadastrar_zoom(stem: str, zoom: str | None) -> bool:
    """Copia o zoom padrão do canal pro stem (não sobrescreve). True se o stem tem zoom."""
    dados = json.loads(ZOOM_JSON.read_text(encoding="utf-8")) if ZOOM_JSON.exists() else {}
    if stem in dados:
        return True
    if not zoom:
        return False
    dados[stem] = zoom
    ZOOM_JSON.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def modo_colagem() -> str:
    """config/thumb.json → 'desligado' | 'teste' | 'ab' | 'padrao' (sem arquivo: desligado)."""
    try:
        modo = json.loads((ROOT / "config" / "thumb.json").read_text(encoding="utf-8")).get("colagem")
    except (OSError, ValueError, AttributeError):
        return "desligado"
    return modo if modo in ("teste", "ab", "padrao") else "desligado"


def agendar_no_processar() -> bool:
    """config/upload.json → agendar_no_processar (o Gu confia no pipeline, 10/11/2026): no fim
    do Processar o 09 já agenda os longos aprovados e a fila de Shorts. Sem a chave: não agenda."""
    try:
        cfg = json.loads((ROOT / "config" / "upload.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and cfg.get("agendar_no_processar") is True


def ids_agendados(pasta: Path) -> set[int]:
    """Blocos que o 09 já subiu (outputs/<pasta>/youtube.json, o registro à prova de falha)."""
    try:
        reg = json.loads((pasta / "youtube.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {int(nn) for nn, r in reg.items()
            if str(nn).isdigit() and isinstance(r, dict) and r.get("youtube_id")} \
        if isinstance(reg, dict) else set()


def agendar(stem: str, pasta: Path, ids: list[int], res: dict) -> None:
    """Sobe os longos aprovados (privado + publishAt, slots do config) e depois a fila de
    Shorts inteira (o Short só sai depois do longo dele). Falha ou cota no fim vira aviso:
    os cortes estão prontos, dá pra rodar o 09 de novo à mão; os Shorts que sobrarem a
    tarefa das 17h50 (shorts_oculto) sobe."""
    if not ids:
        return
    antes = ids_agendados(pasta)                     # "Tentar de novo": não conta os de antes
    rodar("09_upload.py", stem)
    depois = ids_agendados(pasta)
    faltam = sorted(set(ids) - depois)
    res["agendados"] = len((depois - antes) & set(ids))
    if faltam:
        res["avisos"].append(f"{stem}: {len(faltam)} longo(s) não agendado(s) "
                             f"(blocos {', '.join(map(str, faltam))}; cota ou falha no upload) — "
                             f"rode 09_upload.py {stem}")
    if res["agendados"] and not rodar("09_upload.py", "todos", "--shorts"):
        res["avisos"].append(f"{stem}: upload de Shorts falhou ou ficou pra depois "
                             f"(a tarefa das 17h50 tenta de novo; veja o 09_upload.py todos --shorts)")


ROTULOS = {"01_baixar.py": "baixando", "pipeline.py": "pipeline", "11_revisor.py": "revisor",
           "10_shorts.py": "Shorts", "07b_colagem.py": "thumb colagem", "09_upload.py": "agendando"}


ULTIMO_CODIGO = 0   # exit do último rodar(): o processar() distingue o portão (4) de falha


def rodar(script: str, *args: str) -> bool:
    global ULTIMO_CODIGO
    marcar_etapa(ROTULOS.get(script, script))
    print(f"\n>> {script} {' '.join(args)}", flush=True)
    ULTIMO_CODIGO = subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                                   cwd=ROOT).returncode
    return ULTIMO_CODIGO == 0


def ja_baixado(stem: str) -> bool:
    """O 01 só grava o .url depois do download inteiro: .mp4 + .url = baixado de verdade."""
    return (INPUTS / f"{stem}.mp4").exists() and (INPUTS / f"{stem}.url").exists()


def causa_da_falha(stem: str, desde: str) -> str:
    """Motivo real de um step que falhou (ex.: "sem crédito na API"), do evento de falha que o
    pipeline/script gravou no banco desde `desde`. Vira a mensagem do alerta no painel, que
    sem isso só dizia "pipeline.py falhou". Começa pelo nome do step (04b_polir...), então o
    alerta some quando esse step roda ok depois. "" = não achou (banco fora do ar etc.)."""
    try:
        con = conectar()
        try:
            r = con.execute("SELECT etapa, mensagem FROM eventos WHERE stem = ? AND status = 'falha' "
                            "AND agente != 'curador' AND ts >= ? "
                            "ORDER BY (agente = 'pipeline') DESC, id DESC LIMIT 1",
                            (stem, desde)).fetchone()
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001 — banco é best-effort
        print(f"[aviso] não li a causa da falha ({e})", file=sys.stderr)
        return ""
    if not r:
        return ""
    msg = re.sub(r"^exit -?\d+:?\s*", "", r["mensagem"] or "").removeprefix("[!] ").strip()
    return f"{r['etapa']}: {msg}" if msg else r["etapa"]


def sem_politica(stem: str) -> str | None:
    """Motivo do portão (_politica) se a live parou nele; None se passou ou não chegou lá."""
    from _paths import achar_pasta
    try:
        veredito = _politica.ler(achar_pasta(stem))
    except (SystemExit, Exception):  # noqa: BLE001 — sem pasta = não chegou no portão
        return None
    if veredito is None or veredito["passa"]:
        return None
    return veredito.get("motivo") or "live sem política"


def processar(item: dict) -> dict:
    """Baixa, roda o pipeline com polimento + legenda, revisa e gera a lista de publicação."""
    from _paths import achar_pasta
    from _publicacao import aprovados, gerar

    stem = item["stem"]
    marcar_etapa("preparando", stem=stem)
    _custo.checar_orcamento(stem, "curador")    # stem reaproveitado já pode ter estourado
    res = {"stem": stem, "titulo": item["titulo"], "canal": item["canal"],
           "ok": False, "aprovados": 0, "publicacao": None, "avisos": []}
    if not cadastrar_zoom(stem, item.get("zoom")):
        res["avisos"].append(f"{stem}: canal sem zoom calibrado — confira os overlays "
                             f"(calibrar_zoom.py, depois pipeline.py {stem} --desde=4)")
    upsert_video(stem, fonte_url=item["url"], status="curadoria",
                 origem=item.get("origem") or "curador")
    colagem = modo_colagem()
    etapas = [("01_baixar.py", item["url"], stem),
              ("pipeline.py", stem, "--polir"),
              ("11_revisor.py", stem)]
    if ja_baixado(stem):            # "Tentar de novo" depois do download: o 01 recusaria o stem
        print(f"\n>> 01_baixar.py pulado: inputs/{stem}.mp4 já está baixado")
        etapas = etapas[1:]
    for script, *args in etapas:
        if script == "11_revisor.py" and colagem in ("padrao", "ab"):   # revisor já avalia a colagem
            flag = "--aplicar" if colagem == "padrao" else "--ab"   # ab: só b/c; a fica no template
            if not rodar("07b_colagem.py", stem, flag):
                res["avisos"].append(f"{stem}: thumb colagem falhou, ficou o template atual")
        inicio = datetime.now().isoformat(timespec="seconds")
        if not rodar(script, *args):
            # só o exit 4 do pipeline é o portão: politica.json velho não mascara outra falha
            if script == "pipeline.py" and ULTIMO_CODIGO == _politica.EXIT_SEM_POLITICA \
                    and (motivo := sem_politica(stem)) is not None:
                res["sem_politica"] = motivo
                evento(stem, "curador_pipeline", "ok", agente="curador",
                       mensagem=f"descartada no portão de política: {motivo}")
                return res
            causa = causa_da_falha(stem, inicio)
            res["erro"] = f"{script} falhou" + (f": {causa}" if causa else "")
            evento(stem, "curador_pipeline", "falha", agente="curador", mensagem=res["erro"])
            return res
    pasta = achar_pasta(stem)
    # Short só de corte aprovado ($0, ~1 min cada) e só depois da auditoria: até lá não sobe
    for bloco in aprovados(pasta) if auditoria_aprovada() else []:
        if not rodar("10_shorts.py", stem, f"--bloco={bloco['id']}"):
            res["avisos"].append(f"{stem}: Short do bloco {bloco['id']} falhou "
                                 f"(10_shorts.py {stem} --bloco={bloco['id']})")
    if colagem == "teste":                         # ~US$ 0.03/bloco; não mexe nas thumbs que sobem
        if rodar("07b_colagem.py", stem):
            res["colagem"] = str(pasta / "thumbs" / "colagem")
        else:
            res["avisos"].append(f"{stem}: thumb colagem (teste) falhou (07b_colagem.py {stem})")
    caminho, lista = gerar(pasta)
    res.update(ok=True, aprovados=len(lista), publicacao=str(caminho) if caminho else None)
    if auditoria_aprovada() and agendar_no_processar():
        agendar(stem, pasta, [b["id"] for b in aprovados(pasta)], res)
    msg = f"{len(lista)} corte(s) pronto(s) pra publicar"
    if "agendados" in res:
        msg += f", {res['agendados']} agendado(s) no YouTube"
    evento(stem, "curador_pipeline", "ok", agente="curador", mensagem=msg)
    return res


def processar_seguro(item: dict) -> dict:
    """processar() sem derrubar a rodada: erro de um vídeo vira falha dele e segue."""
    try:
        return processar(item)
    except (Exception, SystemExit) as e:  # noqa: BLE001 — achar_pasta ambíguo dá SystemExit
        erro = f"{type(e).__name__}: {e}"[:300]
        evento(item["stem"], "curador_pipeline", "falha", agente="curador", mensagem=erro)
        return {"stem": item["stem"], "titulo": item["titulo"], "canal": item["canal"],
                "ok": False, "aprovados": 0, "publicacao": None, "avisos": [], "erro": erro}


# --- outro processamento em andamento ---------------------------------------------------

# Scripts que pesam (GPU/disco/API) ou mexem nas pastas de outputs. 09 (upload) e 12-15
# (só leitura) não contam; o próprio 13 nem casa.
PESADOS_RE = re.compile(r"scripts[\\/](?:0[1-8]\w*|10_shorts|11_revisor|pipeline)\.py", re.I)
CREATE_NO_WINDOW = 0x08000000


def _listar_processos() -> list[tuple[int, str]]:
    """[(pid, linha de comando)] de todos os processos. Windows via CIM (sem psutil)."""
    if sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_Process | ForEach-Object "
               "{ \"$($_.ProcessId) $($_.CommandLine)\" }"]
        flags = CREATE_NO_WINDOW
    else:
        cmd, flags = ["ps", "-eo", "pid=,args="], 0
    saida = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, check=True,
                           creationflags=flags).stdout
    procs = []
    for linha in saida.splitlines():
        pid, _, args = linha.strip().partition(" ")
        if pid.isdigit():
            procs.append((int(pid), args))
    return procs


def processamento_em_andamento(listar=_listar_processos) -> list[str]:
    """Linhas de comando de pipeline rodando fora desta rodada (manual, outra sessão...).
    Chamado antes do 01_baixar desta rodada, então nenhum filho nosso aparece aqui.
    Não deu pra listar = segue (só avisa): travar o canal por erro de leitura é pior."""
    try:
        procs = listar()
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[aviso] não consegui listar os processos ({e}); sigo sem checar", file=sys.stderr)
        return []
    return [args for pid, args in procs if pid != os.getpid() and PESADOS_RE.search(args)]


def resumir_ocupado(ocupado: list[str]) -> str:
    """'01_baixar.py renan_x': script + 1º argumento que não é flag nem URL."""
    linha = ocupado[-1]
    m = PESADOS_RE.search(linha)
    if not m:
        return "?"
    alvo = next((a.strip('"') for a in linha[m.end():].split()
                 if not a.lstrip('"').startswith(("-", "http"))), "")
    nome = re.split(r"[\\/]", m.group(0))[-1]       # Path().name não separa \ no Linux
    return f"{nome} {alvo}".strip()


def esperar_livre(espera_min: int = ESPERA_OCUPADO_MIN, intervalo_s: int = CHECA_OCUPADO_S,
                  checar=processamento_em_andamento, dormir=time.sleep) -> list[str]:
    """Espera o outro processamento acabar (até espera_min). Devolve o que ainda roda
    ([] = livre pra processar)."""
    ocupado = checar()
    fim = time.monotonic() + espera_min * 60
    while ocupado and time.monotonic() < fim:
        quem = resumir_ocupado(ocupado)
        marcar_etapa(f"esperando outro processamento terminar ({quem})")
        print(f"[espera] outro processamento rodando: {quem}", flush=True)
        dormir(intervalo_s)
        ocupado = checar()
    return ocupado


# --- resumo -------------------------------------------------------------------------------

def escrever_resumo(rodada: dict) -> str:
    est = rodada.get("estoque") or {"longos": 0, "shorts": 0, "dias": 0}
    sugerir = rodada.get("modo") == "sugerir"
    linhas = [f"# Curador — {rodada['quando']}", "",
              f"Custo de curadoria: US$ {rodada['custo']:.3f} · "
              f"{len(rodada['processados'])} vídeo(s) processado(s)"
              + (" · modo sugerir (você escolhe no painel)" if sugerir else ""),
              f"Estoque no início: {_texto_estoque(est)}"]
    if rodada.get("modo_evento"):
        ev = rodada["modo_evento"]
        linhas.append(f"**Modo evento** até {ev['ate']:%d/%m} ({ev['tema']}): "
                      + ("prioriza o tema nas sugestões" if sugerir else
                         "processa mesmo com o canal coberto")
                      + "; publicacao.txt com datas na frente dos agendados")
    if rodada.get("estoque_depois"):
        d = rodada["estoque_depois"]
        linhas.append(f"Estoque no fim: {_texto_estoque(d)}")
    linhas.append("")
    prontos = [p for p in rodada["processados"] if p.get("aprovados")]
    if prontos:
        linhas.append("## Prontos pra publicar")
        linhas += [f"- **{p['aprovados']} corte(s)** de {p['canal']}: {p['titulo']} → "
                   f"`{p['publicacao']}`" for p in prontos]
        linhas.append("")
    if rodada.get("termos_semana"):
        linhas.append("## Termos de pesquisa da semana (busca do YouTube → views)")
        linhas += [f"- **{t['termo']}** — {t['views']} views" for t in rodada["termos_semana"]]
        linhas += ["- O Editor recebe esta lista; resumo completo em `state/analytics_semanal.md`", ""]
    if rodada.get("em_alta"):
        linhas.append("## Vídeos antigos em alta (o Curador prioriza lives desses temas)")
        linhas += [f"- **{x['tema']}** — {x['views_semana']} views na semana "
                   f"({x['fator']:.0f}x o ritmo de antes)" for x in rodada["em_alta"][:MAX_TEMAS_ALTA]]
        linhas.append("")
    if rodada.get("thumb_ab"):
        linhas += ["## Thumb A/B (Testar e comparar)", f"- {rodada['thumb_ab']}",
                   "- Resultado novo: `uv run py scripts/16_thumb_ab.py registrar <stem> <vídeo> "
                   "<a|b|c|empate>`", ""]
    colagens = [p for p in rodada["processados"] if p.get("colagem")]
    if colagens:
        linhas.append("## Thumb colagem (teste)")
        linhas += [f"- {p['canal']}: {p['titulo']} → `{p['colagem']}` (3 variantes por bloco; "
                   "compare com as thumbs atuais antes de virar padrão)" for p in colagens]
        linhas.append("")
    zerados = [p for p in rodada["processados"] if p["ok"] and not p.get("aprovados")]
    if zerados:
        linhas.append("## Processados sem corte aprovado")
        linhas += [f"- {p['canal']}: {p['titulo']} (veja o revisao.json de {p['stem']})"
                   for p in zerados]
        linhas.append("")
    barradas = [p for p in rodada["processados"] if "sem_politica" in p]
    if barradas:
        linhas.append("## Barradas no portão de política (só centavos)")
        linhas += [f"- {p['canal']}: {p['titulo']} — {p['sem_politica']}" for p in barradas]
        linhas.append("")
    falhas = [p for p in rodada["processados"] if not p["ok"] and "sem_politica" not in p]
    if falhas:
        linhas.append("## Falhas")
        linhas += [f"- {p['stem']}: {p.get('erro') or 'falhou'}" for p in falhas]
        linhas.append("")
    if sugerir:
        novas = {x["url"] for x in rodada["fila"]}
        linhas.append("## Sugestões do Curador (painel → aba Hoje → Processar)")
        linhas += [f"- **[{s['prioridade']}]** {s['canal']}: {s['titulo']} "
                   f"({_minutos(s.get('duracao_min'))}) — {s['motivo']} — {s['url']}"
                   + (f" · já cortado por {s['cortado_por']}" if s.get("cortado_por") else "")
                   + (f" · possivelmente já cortado (pelo título) por {s['talvez_cortado_por']}"
                      if s.get("talvez_cortado_por") else "")
                   + (f" · ⚠ {s['risco']}" if s.get("risco") else "")
                   + (" *(nova)*" if s["url"] in novas else "")
                   + (f" · **{s['status']}**" if s["status"] != "sugerida" else "")
                   for s in rodada.get("sugestoes") or []]
        if not rodada.get("sugestoes"):
            linhas.append("- nenhuma sugestão em aberto")
        linhas.append("")
    for titulo, chave in (("Escolhidos", "escolhidos"),
                          *((("Entraram na fila", "fila"),) if not sugerir else ()),
                          ("Recusados", "recusados")):
        if rodada[chave]:
            linhas.append(f"## {titulo}")
            linhas += [f"- {x['canal']}: {x['titulo']} — {x['motivo']}" for x in rodada[chave]]
            linhas.append("")
    avisos = [a for p in rodada["processados"] for a in p["avisos"]]
    if rodada.get("aviso_canal"):
        avisos.insert(0, rodada["aviso_canal"])
    if rodada.get("pulado"):
        avisos.insert(0, rodada["pulado"])
    if rodada.get("estoque_baixo"):
        avisos.insert(0, rodada["estoque_baixo"])
    if rodada.get("rede"):
        avisos.insert(0, rodada["rede"])
    if rodada.get("aviso_placar"):
        avisos.append(rodada["aviso_placar"])
    if rodada.get("aviso_analytics"):
        avisos.append(rodada["aviso_analytics"])
    if rodada.get("aviso_cortes"):
        avisos.append(rodada["aviso_cortes"])
    if rodada.get("falha_llm"):
        avisos.insert(0, f"avaliação dos vídeos novos falhou ({rodada['falha_llm']}); "
                         "eles voltam amanhã")
    if avisos:
        linhas.append("## Avisos")
        linhas += [f"- {a}" for a in avisos]
    texto = "\n".join(linhas).rstrip() + "\n"
    RESUMO.parent.mkdir(parents=True, exist_ok=True)
    RESUMO.write_text(texto, encoding="utf-8")
    return texto


def _minutos(duracao) -> str:
    return f"{duracao:.0f} min" if isinstance(duracao, (int, float)) else "duração ?"


# --- main ---------------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    dry_run = "--dry-run" in argv
    sem_pipeline = "--sem-pipeline" in argv
    forcar = "--forcar" in argv
    cfg = carregar_config()
    pedido = next((a.split("=", 1)[1] for a in argv if a.startswith("--processar=")), None)
    link = next((a.split("=", 1)[1] for a in argv if a.startswith("--link=")), None)

    if link:
        return pedir_link(cfg, link)
    if pedido:
        return pedir(cfg, pedido)
    if dry_run:
        return _rodada(cfg, dry_run, sem_pipeline, forcar)
    if not pegar_trava():
        print(f"[!] Outra rodada do Curador em andamento ({TRAVA.name}). Saindo.")
        return SAIDA_TRAVADO
    codigo = None
    marcar_etapa("lendo os canais", inicio=True)
    evento(None, "curador_rodada", "inicio", agente="curador")
    try:
        destravar_zumbis()
        codigo = _rodada(cfg, dry_run, sem_pipeline, forcar)
    except Exception as e:  # noqa: BLE001 — registra pro painel e deixa o Traceback no log
        evento(None, "curador_rodada", "falha", agente="curador",
               mensagem=f"quebrou em \"{ler_progresso().get('etapa', '?')}\": "
                        f"{type(e).__name__}: {e}"[:300])
        raise
    else:   # falha de um vídeo/LLM já tem evento próprio: a rodada em si terminou
        evento(None, "curador_rodada", "ok", agente="curador", mensagem=f"exit {codigo}")
        return codigo
    finally:
        encerrar_progresso(codigo)
        soltar_trava()


def _canal_de(cfg: dict, nome: str) -> dict:
    return next((c for c in cfg["canais"] if c["nome"] == nome), {})


def proximo_da_fila(estado: dict, desde: date | None = None, minimo: int = 0) -> str | None:
    """Id da fila com maior prioridade; empate = o mais recente. desde/minimo (modo evento):
    só vídeos daquele dia em diante e com prioridade >= minimo. Fonte de terceiros nunca sai
    daqui (rede de segurança, automático, evento, --forcar): só pelo Processar do Gu."""
    fila = [(k, v) for k, v in estado.items() if v.get("decisao") == "fila"
            and not v.get("terceiros")
            and (desde is None or (v.get("data") or "") >= desde.isoformat())
            and v.get("prioridade", 0) >= minimo]
    if not fila:
        return None
    return max(fila, key=lambda kv: (kv[1].get("prioridade", 0), kv[1].get("data") or ""))[0]


def processar_escolhido(cfg: dict, estado: dict, vid: str, rodada: dict, porque: str) -> dict:
    """Processa um vídeo da fila (estoque, rede de segurança ou pedido do Gu) e espelha o
    resultado na sugestão do painel."""
    e = estado[vid]
    canal = _canal_de(cfg, e["canal"])
    item = {"id": vid, "url": e["url"], "titulo": e["titulo"], "canal": e["canal"],
            "prefixo": e.get("prefixo") or canal.get("prefixo", "video"),
            "zoom": e.get("zoom", canal.get("zoom")), "origem": e.get("origem") or "curador"}
    item["stem"] = e.get("stem") or montar_stem(item["prefixo"], item["titulo"])
    e.update(decisao="escolhido", stem=item["stem"])
    gravar_estado(estado)
    gravar_sugestao(vid, status="processando", stem=item["stem"], mensagem=None)
    rodada["escolhidos"].append(e)
    rodada["fila"] = [x for x in rodada["fila"] if x is not e]
    evento(item["stem"], "curadoria", "ok", agente="curador",
           mensagem=f"escolhido ({porque}): {e.get('motivo') or '-'}")
    print(f"\nProcessando: {item['titulo']} ({porque}; ~US$ {CUSTO_POR_VIDEO:.2f})")
    res = processar_seguro(item)
    rodada["processados"].append(res)
    if res["ok"]:
        msg = f"{res['aprovados']} corte(s) pronto(s) pra publicar"
        if "agendados" in res:
            msg += f", {res['agendados']} agendado(s) no YouTube"
        gravar_sugestao(vid, status="processada", mensagem=msg)
        return res
    if "sem_politica" in res:     # não é falha: sai da fila e do painel (custou só centavos)
        e["decisao"] = "sem_politica"
        gravar_estado(estado)
        gravar_sugestao(vid, status="expirada",
                        mensagem=f"descartada no portão: {res['sem_politica']}"[:300])
        return res
    if not (INPUTS / f"{item['stem']}.url").exists():
        # nem baixou: volta pra fila (sem nova chamada de LLM) até MAX_TENTATIVAS
        e["tentativas"] = e.get("tentativas", 0) + 1
        e["decisao"] = "fila" if e["tentativas"] < MAX_TENTATIVAS else "falhou"
        gravar_estado(estado)
    gravar_sugestao(vid, status="falhou", mensagem=(res.get("erro") or "falhou")[:300])
    return res


def _registro_da_sugestao(cfg: dict, s: dict) -> dict:
    """Pedido de uma sugestão que sumiu do state/curadoria.json: remonta pelo banco."""
    canal = _canal_de(cfg, s["canal"])
    return {"titulo": s["titulo"], "canal": s["canal"], "url": s["url"], "data": s["data"],
            "duracao_min": s.get("duracao_min"), "prefixo": canal.get("prefixo", "video"),
            "zoom": canal.get("zoom"), "prioridade": s.get("prioridade") or 0,
            "motivo": s.get("motivo") or "", "tentativas": 0, "decisao": "fila",
            # sem a marca, uma falha antes de baixar devolveria à fila sem proteção da rede
            **({"terceiros": True} if canal.get("terceiros") or s.get("risco") else {})}


def processar_pedidos(cfg: dict, estado: dict, rodada: dict) -> None:
    """Sugestões que o Gu pediu no painel, na ordem do clique, uma de cada vez. Pedido que
    chega enquanto processa outro entra na mesma leva. Outro processamento rodando além da
    espera: para ali, e os pedidos seguem 'pedida' (o próximo clique ou a rodada das 17h
    retomam)."""
    feitos: set[str] = set()                     # banco falhou e não andou o status: não repete
    while True:
        pedidos = sorted((s for s in listar_sugestoes(["pedida"]) if s["video_id"] not in feitos),
                         key=lambda s: s["atualizado_em"])
        if not pedidos:
            return
        s = pedidos[0]
        feitos.add(s["video_id"])
        if ocupado := esperar_livre():
            rodada["pulado"] = (f"pedido do painel esperando: outro processamento já estava "
                                f"rodando ({resumir_ocupado(ocupado)}) após {ESPERA_OCUPADO_MIN} "
                                f"min; \"{s['titulo'][:60]}\" segue pedido")
            evento(None, "curador_pulado", "aviso", agente="curador", mensagem=rodada["pulado"][:300])
            print(f"\n[!] {rodada['pulado']}")
            return
        if s["video_id"] not in estado:
            estado[s["video_id"]] = _registro_da_sugestao(cfg, s)
        estado[s["video_id"]]["origem"] = s.get("origem") or "curador"   # link do painel = manual
        processar_escolhido(cfg, estado, s["video_id"], rodada, "pedido do Gu no painel")


def destravar_zumbis() -> list[str]:
    """Quem tem a trava na mão é o único que processa: sugestão ainda 'processando' é de um
    processo que caiu no meio (PC desligou, kill). Vira 'falhou' pra voltar o botão no painel."""
    zumbis = [s["video_id"] for s in listar_sugestoes(["processando"])]
    for vid in zumbis:
        gravar_sugestao(vid, status="falhou",
                        mensagem="interrompido no meio (o processo caiu); tente de novo")
    return zumbis


def _rodada_vazia(agora: str) -> dict:
    return {"quando": agora, "custo": 0.0, "escolhidos": [], "fila": [], "recusados": [],
            "processados": []}


def pedir(cfg: dict, video_id: str) -> int:
    """--processar=ID (botão do painel): marca a sugestão como pedida e processa os pedidos.
    Outra rodada com a trava: ela processa o pedido antes de terminar (sai com 75)."""
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    if pedir_sugestao(video_id):
        s = next((x for x in listar_sugestoes(["pedida"]) if x["video_id"] == video_id), {})
        evento(None, "curador_pedido", "ok", agente="curador",
               mensagem=f"pedido no painel: {s.get('titulo') or video_id}"[:300])
    elif not any(x["video_id"] == video_id for x in listar_sugestoes(["pedida"])):
        print(f"[!] Sugestão {video_id} não está disponível (não existe ou já foi processada).")
        return 0                                  # clique duplo: nada a fazer, não é falha
    if not pegar_trava():
        print("[!] Outra rodada do Curador em andamento: ela processa o pedido antes de terminar.")
        return SAIDA_TRAVADO
    codigo = None
    marcar_etapa("pedido do painel", inicio=True)
    try:
        destravar_zumbis()
        rodada = _rodada_vazia(datetime.now().isoformat(timespec="seconds"))
        processar_pedidos(cfg, ler_estado(), rodada)
        codigo = 0 if all(p["ok"] for p in rodada["processados"]) else 1
        for p in rodada["processados"]:
            print(f"{'ok' if p['ok'] else 'FALHOU'} · {p['stem']}: "
                  + (f"{p['aprovados']} corte(s) pronto(s)" if p["ok"]
                     else p.get("erro") or p.get("sem_politica", "")))
        return codigo
    finally:
        encerrar_progresso(codigo)
        soltar_trava()


MOTIVO_MANUAL = "link colado no painel"


def ler_link(url: str) -> dict:
    """Metadados de UM vídeo pelo yt-dlp ($0, ~3s). Levanta se não der pra ler."""
    return _ydl({"extractor_args": {"youtube": {"lang": ["pt"]}}}).extract_info(url, download=False)


def canal_do_link(cfg: dict, info: dict) -> dict:
    """Canal monitorado dono do vídeo (pelo channel_id ou pelo @handle), pra herdar prefixo,
    zoom e a marca de terceiros. Fora das fontes = {} (prefixo "video", sem zoom)."""
    chaves = {str(info.get(k) or "").lower().strip("/") for k in ("channel_id", "uploader_id")} - {""}
    for c in cfg.get("canais", []):
        url = (c.get("url") or "").lower().rstrip("/")
        if any(url.endswith("/" + k) for k in chaves):
            return c
    return {}


def pedir_link(cfg: dict, url: str) -> int:
    """--link=URL (campo "Processar link" do painel): vira uma sugestão com origem "manual" e
    segue o mesmo caminho do botão Processar (pedir). Erro de leitura vira evento de falha
    (alerta no painel) e sai com 0: o curador_oculto não acusa uma segunda falha genérica."""
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

    def falhar(msg: str) -> int:
        print(f"[!] {msg}")
        evento(None, "curador_link", "falha", agente="curador", mensagem=msg[:300])
        return 0

    vid = id_do_url(url)
    if not vid:
        return falhar(f"link não parece de vídeo do YouTube: {url[:120]}")
    if vid in ids_ja_processados():
        print(f"[!] {vid} já foi processado (inputs/*.url ou banco). Nada a fazer.")
        return 0
    existente = next((s for s in listar_sugestoes() if s["video_id"] == vid), None)
    if existente and existente["status"] in ("processando", "processada"):
        print(f"[!] {vid} já está {existente['status']}. Nada a fazer.")
        return 0
    if not existente or existente["status"] == "expirada":
        try:
            info = ler_link(f"https://www.youtube.com/watch?v={vid}")
        except Exception as e:  # noqa: BLE001 — privado, removido, sem rede
            return falhar(f"não consegui ler o link {vid} ({type(e).__name__}: {e})")
        if info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            return falhar(f"\"{(info.get('title') or vid)[:60]}\" ainda está ao vivo/agendado "
                          f"ou processando: cole o link de novo quando a live terminar")
        canal = canal_do_link(cfg, info)
        up = info.get("upload_date") or ""
        dur = info.get("duration")
        # status volta pra sugerida (expirada → de novo na mão do Gu); o pedir() logo abaixo pede
        gravar_sugestao(vid, status="sugerida", origem="manual", titulo=info.get("title") or vid,
                        canal=canal.get("nome") or info.get("channel") or info.get("uploader") or "?",
                        duracao_min=round(dur / 60, 1) if dur else None, prioridade=None,
                        motivo=MOTIVO_MANUAL, url=f"https://www.youtube.com/watch?v={vid}",
                        data=f"{up[:4]}-{up[4:6]}-{up[6:]}" if len(up) == 8 else None,
                        risco=RISCO_TERCEIROS if canal.get("terceiros") else None, mensagem=None)
        print(f"Link do painel: {info.get('title')} ({canal.get('nome') or 'canal fora das fontes'})")
        # ok da mesma etapa resolve um alerta de link anterior que falhou
        evento(None, "curador_link", "ok", agente="curador",
               mensagem=f"link do painel: {info.get('title') or vid}"[:300])
    return pedir(cfg, vid)


def sem_longo_amanha(estoque: dict, hoje: date) -> bool:
    """Rede de segurança do modo sugerir: nenhum longo pronto pra publicar nem agendado pra
    amanhã = o canal ficaria sem vídeo."""
    from _cobertura import longos_no_dia
    return not estoque.get("longos") and longos_no_dia(hoje + timedelta(days=1)) == 0


def espelhar_fila(estado: dict) -> None:
    """Fila do state/curadoria.json → sugestões do painel (cria as que faltam, ex.: fila de
    antes do modo sugerir; não mexe no status de quem já existe)."""
    for k, v in estado.items():
        if v.get("decisao") == "fila":
            gravar_sugestao(k, titulo=v.get("titulo"), canal=v.get("canal"),
                            duracao_min=v.get("duracao_min"), prioridade=v.get("prioridade"),
                            motivo=v.get("motivo"), url=v.get("url"), data=v.get("data"),
                            cortado_por=v.get("cortado_por"),
                            talvez_cortado_por=v.get("talvez_cortado_por"),
                            risco=RISCO_TERCEIROS if v.get("terceiros") else None)


def expirar_fila(estado: dict, hoje: date) -> list[str]:
    """Fila mais velha que DIAS_ARQUIVAR vira 'expirado' (mesma regra do conteúdo antigo)."""
    expirados = []
    for k, v in estado.items():
        data = _data_pasta(v.get("data") or "")        # data malformada: não expira (nem quebra)
        if v.get("decisao") == "fila" and data and (hoje - data).days > DIAS_ARQUIVAR:
            v["decisao"] = "expirado"
            expirados.append(k)
    return expirados


def sincronizar_canal(dry_run: bool = False) -> str | None:
    """14_canal: marca o que já está publicado/agendado no NOSSO canal (só leitura, US$ 0).
    Nunca abre o navegador (roda pelo Agendador) e nunca derruba a rodada: devolve o aviso."""
    try:
        import importlib
        res = importlib.import_module("14_canal").sincronizar(interativo=False, dry=dry_run)
    except Exception as e:  # noqa: BLE001 — sem canal, o estoque fica como estava
        print(f"[aviso] não li o canal ({e}): estoque sem o que subiu desde a última leitura",
              file=sys.stderr)
        return f"não li o canal do YouTube ({str(e)[:200]}); rode `uv run py scripts/14_canal.py`"
    print(f"Canal: {len(res['longos'])} longo(s) e {len(res['shorts'])} Short(s) marcados "
          f"como agendado/publicado")
    if res["sem_match"]:
        return (f"{len(res['sem_match'])} vídeo(s) recente(s) do canal sem bloco correspondente "
                f"(título editado no Studio?): " + "; ".join(x["titulo"][:50] for x in res["sem_match"]))
    return None


def placar_thumb_ab() -> str | None:
    """Modo ab (colagem ou clássica): uma linha com o placar do "Testar e comparar"
    (16_thumb_ab) pro resumo."""
    from _paths import modo_thumb
    colagem = modo_colagem() == "ab"
    if not colagem and modo_thumb() != "ab":
        return None
    import importlib
    try:
        ab = importlib.import_module("16_thumb_ab")
        if not colagem:
            return ab.linha_classica(ab.placar_classica())
        p = ab.placar()
        sugestao = ab.sugestao(p)
    except Exception as e:  # noqa: BLE001 — placar é só informativo, nunca derruba a rodada
        return f"placar não lido ({type(e).__name__}): rode `uv run py scripts/16_thumb_ab.py placar`"
    return (f"template {p['template']} x colagem {p['colagem']} (empate {p['empate']}) em "
            f"{p['testes']} teste(s) — {sugestao}")


def atualizar_placar() -> str | None:
    """Placar do canal (15_placar → state/placar.json, aba Hoje do painel), 1x/dia junto com
    a rodada. Nunca abre o navegador e nunca derruba a rodada: devolve o aviso."""
    try:
        import importlib
        importlib.import_module("15_placar").atualizar(interativo=False)
    except Exception as e:  # noqa: BLE001 — placar é só leitura pro painel
        evento(None, "15_placar", "falha", agente="analista", mensagem=str(e)[:300])
        print(f"[aviso] não atualizei o placar do canal ({e})", file=sys.stderr)
        return f"placar do canal não atualizado ({str(e)[:200]}); rode `uv run py scripts/15_placar.py`"
    return None


def coletar_analytics(hoje: date) -> tuple[str | None, list[dict]]:
    """Coleta diária do Analytics por vídeo (17_analytics → banco, aba Analytics do painel).
    Às sextas grava também o resumo semanal (state/analytics_semanal.md) e devolve os termos
    de pesquisa da semana pro resumo. Nunca abre o navegador nem derruba a rodada:
    (aviso | None, termos da semana ou [])."""
    import importlib
    try:
        analytics = importlib.import_module("17_analytics")
        analytics.coletar(interativo=False)
    except Exception as e:  # noqa: BLE001 — coleta é só leitura pro painel
        evento(None, "17_analytics", "falha", agente="analista", mensagem=str(e)[:300])
        print(f"[aviso] não coletei o Analytics ({e})", file=sys.stderr)
        return (f"Analytics por vídeo não coletado ({str(e)[:200]}); rode "
                f"`uv run py scripts/17_analytics.py`"), []
    if hoje.weekday() != 4:                         # sexta = resumo semanal
        return None, []
    analytics.semanal()
    return None, termos_semana()


def _rodada(cfg: dict, dry_run: bool, sem_pipeline: bool, forcar: bool) -> int:
    hoje = date.today()
    estado = ler_estado()
    modo = curador_modo(cfg)
    ja_processados = ids_ja_processados()
    vistos = ja_processados | set(estado)          # já avaliado nunca volta pro LLM
    print(f"Curador · {len(cfg['canais'])} canais · últimos {cfg['dias']} dias · "
          f"{cfg['duracao_min']}-{cfg['duracao_max']} min · modo {modo}")

    novos = []
    for canal in cfg["canais"]:
        itens = listar_canal(canal, cfg["por_canal"])
        print(f"\n{canal['nome']}: {len(itens)} item(ns) recente(s)")
        for item in itens:
            motivo = motivo_filtro(item, cfg, hoje, vistos)
            if motivo is None:                      # data/título exatos só pra quem passou
                item = detalhar(item)
                motivo = motivo_filtro(item, cfg, hoje, vistos)
            if motivo:
                print(f"   - {item['titulo'][:60]} ({motivo})")
            elif item["id"] not in {c["id"] for c in novos}:
                novos.append(item)
                print(f"   + {item['titulo'][:60]} ({item['duracao_s'] // 60} min, {item['data']})")

    if not dry_run:
        marcar_etapa("lendo o nosso canal no YouTube")
    aviso_canal = sincronizar_canal(dry_run)        # antes do estoque: o que já subiu sai dele
    estoque = calcular_estoque(cfg)
    minimo = cfg["estoque"]["dias_minimos"]
    baixo = estoque["dias"] < minimo
    precisa = forcar or (baixo and modo == "automatico")
    evento_on = modo_evento(hoje, cfg)
    print(f"\nEstoque pronto: {_texto_estoque(estoque)} (mínimo {minimo}) → "
          + ("processa 1 vídeo" if precisa else
             "estoque baixo: escolha uma sugestão no painel" if baixo else "não processa hoje"))
    if evento_on:
        print(f"MODO EVENTO até {evento_on['ate']:%d/%m}: " + (
            f"processa 1 vídeo de {evento_on['desde']:%d/%m} em diante mesmo com o canal coberto"
            if modo == "automatico" else "prioriza o tema (modo sugerir: não processa sozinho)"))
    na_fila = sum(1 for v in estado.values() if v.get("decisao") == "fila")
    print(f"{len(novos)} novo(s) pro Claude, {na_fila} na fila")
    if dry_run:
        print("(dry-run: nada foi enviado nem baixado)")
        return 0

    marcar_etapa("atualizando o placar")
    aviso_placar = atualizar_placar()
    marcar_etapa("coletando o Analytics por vídeo")
    aviso_analytics, termos = coletar_analytics(hoje)
    em_alta = em_alta_atual()                       # vídeos antigos em alta → temas pro Claude
    agora = datetime.now().isoformat(timespec="seconds")
    for k, v in estado.items():                     # mandado por link direto: sai da fila
        if v.get("decisao") == "fila" and k in ja_processados:
            v["decisao"] = "manual"
            gravar_sugestao(k, status="processada", mensagem="processado por link direto")
    reconciliar_falhas()                            # falhou e o Gu terminou na mão
    rodada = {**_rodada_vazia(agora), "estoque": estoque, "modo": modo, "aviso_canal": aviso_canal,
              "aviso_placar": aviso_placar, "aviso_analytics": aviso_analytics,
              "termos_semana": termos, "em_alta": em_alta, "modo_evento": evento_on,
              "thumb_ab": placar_thumb_ab()}
    if novos:
        from anthropic import Anthropic
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        evento(None, "curadoria", "inicio", agente="curador",
               mensagem=f"{len(novos)} vídeo(s) novo(s)")
        marcar_etapa(f"Claude avaliando {len(novos)} vídeo(s) novo(s)")
        try:
            avaliacoes, custo = avaliar(Anthropic(), novos, evento_on, em_alta)
        except Exception as e:  # noqa: BLE001 — avaliação falhou: a fila de antes ainda roda
            evento(None, "curadoria", "falha", agente="curador", mensagem=str(e)[:300])
            print(f"[!] Avaliação dos novos falhou ({e}); sigo só com a fila")
            rodada["falha_llm"] = str(e)[:300]
            avaliacoes = {}
        else:
            rodada["custo"] = custo[2]
            evento(None, "curadoria", "llm", agente="curador", tokens_in=custo[0],
                   tokens_out=custo[1], custo_usd=custo[2], mensagem=MODELO)
            print(f"Claude: {custo[0]:,} tok in · {custo[1]:,} tok out · US$ {custo[2]:.3f}")
        for c in novos:
            a = avaliacoes.get(c["id"])
            if a is None:                           # recusa do modelo/id faltando: tenta amanhã
                continue
            registro = {"titulo": c["titulo"], "canal": c["canal"], "url": c["url"],
                        "data": c["data"], "prefixo": c["prefixo"], "zoom": c.get("zoom"),
                        "duracao_min": round((c.get("duracao_s") or 0) / 60) or None,
                        "prioridade": a["prioridade"], "motivo": a["motivo"],
                        "avaliado_em": agora, "tentativas": 0,
                        **({"terceiros": True} if c.get("terceiros") else {}),
                        "decisao": "fila" if a["vale"] else "recusado"}
            estado[c["id"]] = registro
            if a["vale"]:
                rodada["fila"].append(registro)
            else:
                rodada["recusados"].append(registro)
                evento(None, "curadoria", "recusado", agente="curador",
                       mensagem=f"{c['canal']}: {c['titulo']} — {a['motivo']}")
    for k in expirar_fila(estado, hoje):
        gravar_sugestao(k, status="expirada")
    if cfg["canais_corte"]:
        marcar_etapa("procurando cortes já publicados pelos canais de corte")
        try:
            achados = cortes_publicados(cfg["canais_corte"], cfg["cortes_por_canal"])
            marcar_cortados(estado, achados, cortes_sem_link())
        except Exception as e:  # noqa: BLE001 — sem a checagem, a fila segue com a prioridade de antes
            rodada["aviso_cortes"] = f"não conferi os cortes já publicados ({str(e)[:150]})"
            evento(None, "curadoria", "aviso", agente="curador", mensagem=rodada["aviso_cortes"])
    gravar_estado(estado)
    espelhar_fila(estado)

    vid, porque, rede = None, "", False
    pedidos = bool(listar_sugestoes(["pedida"]))
    if not sem_pipeline:
        if evento_on and modo == "automatico":     # conteúdo do evento passa na frente
            vid = proximo_da_fila(estado, evento_on["desde"], PRIORIDADE_EVENTO)
        if vid is None and precisa:
            vid = proximo_da_fila(estado)
        if vid is None and modo == "sugerir" and not pedidos and sem_longo_amanha(estoque, hoje):
            vid = proximo_da_fila(estado)          # rede de segurança: canal ficaria sem vídeo
            rede = vid is not None
        if vid:
            porque = ("rede de segurança: canal sem longo amanhã" if rede else
                      f"prioridade {estado[vid].get('prioridade')}, estoque {estoque['dias']:.1f} dia(s)")
    if modo == "sugerir" and baixo and not rede:
        rodada["estoque_baixo"] = (f"estoque baixo ({estoque['dias']:.1f} dia(s), mínimo {minimo}): "
                                   "escolha uma sugestão no painel (aba Hoje → Processar)")
    if vid and (ocupado := esperar_livre()):
        # nunca dois processamentos ao mesmo tempo: o vídeo fica na fila (sem gastar tentativa)
        rodada["pulado"] = (f"pulei o processamento: outro já estava rodando "
                            f"({resumir_ocupado(ocupado)}) após {ESPERA_OCUPADO_MIN} min de "
                            f"espera; \"{estado[vid]['titulo'][:60]}\" segue na fila")
        evento(None, "curador_pulado", "aviso", agente="curador", mensagem=rodada["pulado"][:300])
        print(f"\n[!] {rodada['pulado']}")
        vid = None
    if vid:
        titulo = estado[vid]["titulo"]
        res = processar_escolhido(cfg, estado, vid, rodada, porque)
        if rede:
            rodada["rede"] = (f"processei \"{titulo}\" porque o canal ficaria sem vídeo amanhã"
                              + ("" if res["ok"] else
                                 f" (mas o portão barrou: {res['sem_politica']})"
                                 if "sem_politica" in res else
                                 f" (mas falhou: {res.get('erro', '?')})"))
            evento(res["stem"], "curador_rede", "aviso", agente="curador",
                   mensagem=rodada["rede"][:300])
    if not sem_pipeline and not rodada.get("pulado"):
        processar_pedidos(cfg, estado, rodada)      # o Gu clicou durante a rodada (ou antes)
    if rodada["processados"]:
        rodada["estoque_depois"] = calcular_estoque(cfg)

    rodada["sugestoes"] = listar_sugestoes(["sugerida", "pedida", "falhou"])
    marcar_etapa("escrevendo o resumo")
    print("\n" + escrever_resumo(rodada))
    ok = all(p["ok"] for p in rodada["processados"]) and not rodada.get("falha_llm")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
