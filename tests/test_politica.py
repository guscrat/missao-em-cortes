"""Portão de política (_politica.py) e quem o usa: 03, pipeline, Curador e revisor.
Cliente Anthropic falso: nunca chama API, nunca baixa vídeo."""
import importlib.util
import io
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import _custo
import _politica
from test_curador import _av, _item, cu, raiz, rodada  # noqa: F401

RAIZ = Path(__file__).parent.parent
SCRIPTS = RAIZ / "scripts"

_spec = importlib.util.spec_from_file_location("revisor_pol", SCRIPTS / "11_revisor.py")
rv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rv)


# -- compactar ---------------------------------------------------------------

def test_compactar_agrupa_por_minuto_e_tira_relogio_e_speaker():
    t = ("[00:00:05] Speaker 1: oi gente\n[00:00:40] Speaker 2: bora\n"
         "[00:01:10] sem speaker aqui\n[01:13:00] Arthur: fim\n")
    assert _politica.compactar(t).splitlines() == [
        "[0] oi gente bora", "[1] sem speaker aqui", "[73] fim"]


def test_compactar_respeita_max_chars_e_amostra_comeco_meio_e_fim():
    t = "\n".join(f"[{m // 60:02d}:{m % 60:02d}:00] Speaker 1: " + f"fala{m} " * 5
              for m in range(200))
    saida = _politica.compactar(t, max_chars=1500)
    assert len(saida) <= 1500
    mins = [int(l[1:l.index("]")]) for l in saida.splitlines() if l.startswith("[")]
    assert mins[0] == 0 and mins[-1] >= 150 and any(60 < m < 140 for m in mins)


def test_compactar_vazio():
    assert _politica.compactar("") == ""


# -- checar / ler / marcar ---------------------------------------------------

TRANSCR = "[00:00:01] Speaker 1: o PL racha sobre o Flávio\n"


class _Msgs:
    def __init__(self, texto, stop="end_turn"):
        self.chamadas = 0
        self.texto, self.stop = texto, stop

    def create(self, **kw):
        self.chamadas += 1
        self.kw = kw
        return SimpleNamespace(
            model="claude-haiku-5-5", stop_reason=self.stop,
            content=[SimpleNamespace(type="text", text=self.texto)],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=50,
                                  cache_creation_input_tokens=0, cache_read_input_tokens=0))


@pytest.fixture
def live(tmp_path, monkeypatch, banco):
    pasta = tmp_path / "outputs" / "2026-11-22_x"
    pasta.mkdir(parents=True)
    (pasta / "transcricao.txt").write_text(TRANSCR, encoding="utf-8")
    msgs = _Msgs(json.dumps({"passa": True, "temas": ["racha no PL", "prisão de X"], "minutos": 30,
                             "motivo": "tem racha"}))
    monkeypatch.setattr(_politica, "_cliente", lambda: SimpleNamespace(messages=msgs))
    return pasta, msgs


def test_checar_grava_json_e_registra_evento_llm(live, banco):
    pasta, msgs = live
    v = _politica.checar("x", pasta)
    assert v["passa"] is True and v["temas"] == ["racha no PL", "prisão de X"] and v["minutos"] == 30
    assert json.loads((pasta / "politica.json").read_text(encoding="utf-8"))["passa"] is True
    ev = banco("SELECT * FROM eventos WHERE etapa='03_politica'")
    assert len(ev) == 1 and ev[0]["status"] == "llm" and ev[0]["agente"] == "curador"
    assert msgs.kw["model"] == "claude-haiku-5-5"


def test_checar_mesma_transcricao_nao_chama_de_novo(live):
    pasta, msgs = live
    _politica.checar("x", pasta)
    _politica.checar("x", pasta)
    assert msgs.chamadas == 1


def test_checar_transcricao_diferente_chama_de_novo(live):
    pasta, msgs = live
    _politica.checar("x", pasta)
    (pasta / "transcricao.txt").write_text(TRANSCR + "[00:02:00] mais uma fala\n", encoding="utf-8")
    _politica.checar("x", pasta)
    assert msgs.chamadas == 2


def test_checar_chama_orcamento_e_estouro_nao_chama_api(live, monkeypatch):
    pasta, msgs = live
    visto = []

    def boom(stem, etapa):
        visto.append((stem, etapa))
        raise _custo.OrcamentoEstourado("estourou")
    monkeypatch.setattr(_custo, "checar_orcamento", boom)
    with pytest.raises(_custo.OrcamentoEstourado):
        _politica.checar("x", pasta)
    assert visto == [("x", "03_politica")] and msgs.chamadas == 0


def test_checar_recusa_levanta(live):
    pasta, msgs = live
    msgs.stop = "refusal"
    with pytest.raises(RuntimeError, match="recusou"):
        _politica.checar("x", pasta)
    assert not (pasta / "politica.json").exists()


def test_duracao_min_e_o_ultimo_minuto_com_fala():
    assert _politica.duracao_min("") == 0
    assert _politica.duracao_min("[00:00:05] a\n[02:41:10] Speaker 1: b\n[01:00:00] c\n") == 161


def test_decidir_poucos_minutos_reprova_mesmo_com_modelo_dizendo_passa():
    v = _politica.decidir({"passa": True, "temas": ["x", "y"], "minutos": 10, "motivo": "tem"}, 162)
    assert v["passa"] is False and v["duracao_min"] == 162 and v["minutos"] == 10
    assert "só ~10 de 162 min" in v["motivo"] and "mínimo 20" in v["motivo"]
    assert v["motivo"].endswith(": tem")


def test_decidir_minutos_e_temas_suficientes_passa_sem_olhar_fracao():
    v = _politica.decidir({"temas": ["x", "y"], "minutos": 25, "motivo": "tem"}, 300)
    assert v["passa"] is True and v["motivo"] == "tem"


def test_decidir_piso_de_20_minutos():
    t = ["a", "b"]
    assert _politica.decidir({"temas": t, "minutos": 19}, 30)["passa"] is False
    assert _politica.decidir({"temas": t, "minutos": 20}, 30)["passa"] is True


def test_decidir_poucos_temas_reprova_e_mantem_motivo():
    v = _politica.decidir({"temas": ["a", " ", ""], "minutos": 90, "motivo": "variedades"}, 120)
    assert v["passa"] is False and v["temas"] == ["a"]
    assert v["motivo"] == "só 1 tema(s) que rende(m) corte (mínimo 2): variedades"


def test_decidir_ignora_passa_do_modelo():
    v = _politica.decidir({"passa": True, "temas": [], "minutos": 100, "motivo": "variedades"}, 120)
    assert v["passa"] is False and v["motivo"].endswith(": variedades")
    assert "passa" not in _politica.SCHEMA["properties"]


def test_checar_reprova_pelo_codigo_com_poucos_minutos(live):
    pasta, msgs = live
    msgs.texto = json.dumps({"temas": ["a", "b"], "minutos": 5, "motivo": "pouco"})
    v = _politica.checar("x", pasta)
    assert v["passa"] is False and "mínimo 20" in v["motivo"]
    assert _politica.ler(pasta)["passa"] is False


def test_checar_resposta_cortada_levanta_sem_gravar(live):
    pasta, msgs = live
    msgs.stop = "max_tokens"
    msgs.texto = '{"temas": ["a", "b'          # JSON truncado
    with pytest.raises(RuntimeError, match="max_tokens"):
        _politica.checar("x", pasta)
    assert not (pasta / "politica.json").exists()
    assert msgs.kw["max_tokens"] == _politica.MAX_TOKENS


def test_checar_sem_bloco_de_texto_levanta_sem_gravar(live, monkeypatch):
    pasta, _ = live

    class SemTexto:
        def create(self, **kw):
            return SimpleNamespace(
                model="claude-haiku-5-5", stop_reason="end_turn", content=[],
                usage=SimpleNamespace(input_tokens=10, output_tokens=0,
                                      cache_creation_input_tokens=0, cache_read_input_tokens=0))
    monkeypatch.setattr(_politica, "_cliente", lambda: SimpleNamespace(messages=SemTexto()))
    with pytest.raises(RuntimeError, match="sem veredito"):
        _politica.checar("x", pasta)
    assert not (pasta / "politica.json").exists()


def test_ler_sem_arquivo_ou_invalido(tmp_path):
    assert _politica.ler(tmp_path) is None
    (tmp_path / "politica.json").write_text("{lixo", encoding="utf-8")
    assert _politica.ler(tmp_path) is None
    (tmp_path / "politica.json").write_text('{"x": 1}', encoding="utf-8")
    assert _politica.ler(tmp_path) is None


def test_marcar_sem_politica_e_ler(tmp_path):
    _politica.marcar_sem_politica(tmp_path, "zero blocos")
    v = _politica.ler(tmp_path)
    assert v["passa"] is False and v["motivo"] == "zero blocos"


def test_marcar_sem_politica_preserva_temas_do_veredito(tmp_path):
    (tmp_path / "politica.json").write_text(
        json.dumps({"passa": True, "temas": ["a"], "minutos": 5, "motivo": "ok"}), encoding="utf-8")
    _politica.marcar_sem_politica(tmp_path, "nenhum bloco")
    v = _politica.ler(tmp_path)
    assert v["passa"] is False and v["temas"] == ["a"] and v["motivo"] == "nenhum bloco"


# -- Curador -----------------------------------------------------------------

@pytest.fixture
def pasta_curador(raiz, monkeypatch):
    import _paths
    pasta = raiz / "outputs" / "2026-11-22_renan_x"
    pasta.mkdir(parents=True)
    monkeypatch.setattr(_paths, "achar_pasta", lambda stem: pasta)
    return pasta


def _rodar_falso(monkeypatch, codigo_pipeline, chamadas=None):
    """rodar() do Curador falso: o pipeline sai com `codigo_pipeline`, o resto com 0."""
    def rodar(s, *a):
        if chamadas is not None:
            chamadas.append(s)
        cu.ULTIMO_CODIGO = codigo_pipeline if s == "pipeline.py" else 0
        return cu.ULTIMO_CODIGO == 0
    monkeypatch.setattr(cu, "rodar", rodar)


def test_curador_portao_reprovou_nao_e_falha(pasta_curador, monkeypatch, banco):
    _politica.marcar_sem_politica(pasta_curador, "papo de futebol")
    chamadas = []
    _rodar_falso(monkeypatch, 4, chamadas)
    res = cu.processar({**_item("a"), "stem": "renan_x"})
    assert chamadas == ["01_baixar.py", "pipeline.py"]     # revisor nao roda
    assert "erro" not in res and res["sem_politica"] == "papo de futebol" and not res["ok"]
    assert not banco("SELECT 1 FROM eventos WHERE agente='curador' AND status='falha'")
    assert banco("SELECT 1 FROM eventos WHERE etapa='curador_pipeline' AND status='ok'")


def test_curador_politica_json_velho_nao_mascara_outra_falha(pasta_curador, monkeypatch, banco):
    # reprovado numa rodada antiga, mas agora o pipeline falhou por outro motivo (exit 1)
    _politica.marcar_sem_politica(pasta_curador, "papo de futebol")
    _rodar_falso(monkeypatch, 1)
    res = cu.processar({**_item("a"), "stem": "renan_x"})
    assert "sem_politica" not in res and "pipeline.py falhou" in res["erro"]


def test_curador_pipeline_falhou_sem_politica_json_continua_falha(pasta_curador, monkeypatch, banco):
    _rodar_falso(monkeypatch, 4)
    res = cu.processar({**_item("a"), "stem": "renan_x"})
    assert "sem_politica" not in res and "pipeline.py falhou" in res["erro"]
    assert banco("SELECT 1 FROM eventos WHERE agente='curador' AND status='falha'")


def test_curador_pipeline_falhou_com_portao_aprovado_continua_falha(pasta_curador, monkeypatch, banco):
    (pasta_curador / "politica.json").write_text(
        json.dumps({"passa": True, "temas": [], "minutos": 9, "motivo": "ok"}), encoding="utf-8")
    _rodar_falso(monkeypatch, 4)
    res = cu.processar({**_item("a"), "stem": "renan_x"})
    assert "sem_politica" not in res and "erro" in res


def test_curador_processar_escolhido_expira_a_sugestao(pasta_curador, monkeypatch, banco):
    _politica.marcar_sem_politica(pasta_curador, "papo de futebol")
    _rodar_falso(monkeypatch, 4)
    cu.gravar_sugestao("a", titulo="Live Alfa", canal="Renan Santos", url="https://x/a",
                       data="2026-11-21", prioridade=5, motivo="m")
    e = {"titulo": "Live Alfa", "canal": "Renan Santos", "url": "https://x/a", "prefixo": "renan",
         "zoom": None, "decisao": "fila", "motivo": "m", "stem": "renan_x"}
    estado = {"a": e}
    rodada = {"escolhidos": [], "fila": [e], "processados": []}
    res = cu.processar_escolhido({"canais": []}, estado, "a", rodada, "teste")
    assert "sem_politica" in res and e["decisao"] == "sem_politica"
    s, = cu.listar_sugestoes()
    assert s["status"] == "expirada" and "descartada no portão: papo de futebol" in s["mensagem"]


# -- Revisor -----------------------------------------------------------------

OK = {"titulo_fiel": True, "titulo_problema": "", "thumb_ok": True, "thumb_problema": "",
      "tela_compartilhada": False, "tela_problema": "", "corte_sem_sentido": False,
      "sentido_problema": ""}


def test_revisor_fora_de_pauta_descarta():
    est, motivo = rv.decidir({**OK, "fora_de_pauta": True, "pauta_problema": "futebol"})
    assert est == "descartado" and "fora de pauta: futebol" in motivo


def test_revisor_sem_o_campo_fora_de_pauta_aprova_como_antes():
    assert rv.decidir(OK) == ("aprovado", None)
    assert rv.decidir({**OK, "fora_de_pauta": False, "pauta_problema": ""}) == ("aprovado", None)


def test_revisor_schema_exige_os_campos_novos():
    assert {"fora_de_pauta", "pauta_problema"} <= set(rv.SCHEMA["required"])


# -- pipeline.py -------------------------------------------------------------

def _rodar_pipeline(monkeypatch, argv, codigo_03):
    cmds = []

    class FakePopen:
        def __init__(self, cmd, *a, **k):
            self.script = Path(cmd[1]).name
            cmds.append((self.script, list(cmd[2:])))
            self.stderr = io.BufferedReader(io.BytesIO(b""))

        def wait(self):
            return codigo_03 if self.script == "03_segmentar.py" else 0

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, *a, **k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(sys, "argv", ["pipeline.py", "stem_x", "--desde=3", *argv])
    saida = None
    try:
        runpy.run_path(str(SCRIPTS / "pipeline.py"), run_name="__main__")
    except SystemExit as e:
        saida = e
    return cmds, saida


def test_pipeline_03_exit_4_sai_4_com_evento_ok(monkeypatch, banco):
    cmds, saida = _rodar_pipeline(monkeypatch, [], 4)
    assert saida is not None and saida.code == _politica.EXIT_SEM_POLITICA == 4
    assert [s for s, _ in cmds] == ["03_segmentar.py"]
    ev = banco("SELECT status FROM eventos WHERE etapa='03_segmentar' AND agente='pipeline'")
    assert "ok" in [e["status"] for e in ev] and "falha" not in [e["status"] for e in ev]


def test_pipeline_03_outro_exit_continua_falha(monkeypatch, banco):
    _, saida = _rodar_pipeline(monkeypatch, [], 1)
    assert saida is not None and saida.code != 4
    assert banco("SELECT 1 FROM eventos WHERE etapa='03_segmentar' AND status='falha'")


def test_pipeline_repassa_sem_portao_ao_03(monkeypatch, banco):
    cmds, _ = _rodar_pipeline(monkeypatch, ["--sem-portao"], 0)
    assert "--sem-portao" in dict(cmds)["03_segmentar.py"]
    cmds, _ = _rodar_pipeline(monkeypatch, [], 0)
    assert "--sem-portao" not in dict(cmds)["03_segmentar.py"]


# -- guarda editorial: a regua nos 3 prompts ---------------------------------

def test_regua_de_politica_esta_no_03_no_curador_e_no_revisor():
    seg = (RAIZ / "prompts" / "segmentacao.md").read_text(encoding="utf-8")
    assert "Só política" in seg and '"blocos": []' in seg
    for nome, texto in (("03", seg), ("curador", cu.SISTEMA), ("revisor", rv.SISTEMA)):
        for termo in ("futebol", "teoria", "relacionamento"):
            assert termo in texto, (nome, termo)
    assert _politica.CRITERIO in cu.SISTEMA and _politica.CRITERIO in rv.SISTEMA
    assert "Vorcaro" in _politica.CRITERIO


def test_03_so_roda_o_portao_no_caminho_pago_e_respeita_sem_portao():
    fonte = (SCRIPTS / "03_segmentar.py").read_text(encoding="utf-8")
    assert '"--sem-portao" in sys.argv' in fonte
    assert fonte.index("_politica.checar") > fonte.index('if acao == "reaproveitar"')
    assert "sys.exit(_politica.EXIT_SEM_POLITICA)" in fonte


# -- Curador: resumo e rede de segurança com sem_politica ---------------------

def test_resumo_com_processado_sem_politica_nao_quebra_e_lista_na_secao(raiz):
    proc = [{"stem": "a", "titulo": "Live A", "canal": "Renan", "ok": False, "aprovados": 0,
             "publicacao": None, "avisos": [], "sem_politica": "só ~5 de 90 min são política"},
            {"stem": "b", "titulo": "Live B", "canal": "Kim", "ok": False, "aprovados": 0,
             "publicacao": None, "avisos": [], "erro": "pipeline.py falhou"}]
    rod = {"quando": "2026-12-10T09:00:00", "custo": 0.0, "escolhidos": [], "fila": [],
           "recusados": [], "processados": proc}
    texto = cu.escrever_resumo(rod)
    assert "## Barradas no portão de política" in texto
    assert "- Renan: Live A — só ~5 de 90 min são política" in texto
    assert "## Falhas" in texto and "- b: pipeline.py falhou" in texto
    assert "- a:" not in texto                 # barrada não aparece como falha
    sem_erro = {**rod, "processados": proc[:1]}
    assert "## Falhas" not in cu.escrever_resumo(sem_erro)


def test_rede_de_seguranca_com_sem_politica_diz_que_o_portao_barrou(raiz, rodada, monkeypatch):
    from test_curador_sugerir import _modo
    _modo(raiz, "sugerir")
    rodada["estoque"] = {"longos": 0, "shorts": 0, "dias": 0.0}
    rodada["listar"] = {"renan": [_item("a", "Live Alfa")]}
    rodada["avaliacoes"] = {"a": _av(True, 6)}

    def processar(item):
        return {"stem": item["stem"], "titulo": item["titulo"], "canal": item["canal"],
                "ok": False, "aprovados": 0, "publicacao": None, "avisos": [],
                "sem_politica": "papo de futebol"}
    monkeypatch.setattr(cu, "processar", processar)
    cu.main([])
    resumo = cu.RESUMO.read_text(encoding="utf-8")
    assert "(mas o portão barrou: papo de futebol)" in resumo
    assert "Barradas no portão de política" in resumo
