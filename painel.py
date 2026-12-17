#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Painel de Metas Fiscais para TV — dados do Sistema Acessórias.

Roda 100% local: consulta a API REST do Acessórias com o token do escritório,
calcula a "meta" atual e serve a tela em http://localhost:8080.
Não usa IA nem consome tokens do Claude.

Uso:
    python painel.py                     -> inicia o painel
    python painel.py --demo              -> inicia com dados fictícios (para testar a tela)
    python painel.py --listar-obrigacoes -> lista os nomes de obrigações do setor (para ajustar o config.json)
    python painel.py --testar            -> testa o token e mostra quantas empresas/usuários a API retorna
"""
import calendar
import datetime as dt
import json
import os
import random
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "config.json")
CACHE_PATH = os.path.join(BASE, "cache_estado.json")
WEB_DIR = os.path.join(BASE, "web")
FOTOS_DIR = os.path.join(BASE, "fotos")
SONS_DIR = os.path.join(BASE, "sons")
API = "https://api.acessorias.com"

LOCK = threading.Lock()
ESTADO = {"status": "carregando", "mensagem": "Iniciando...", "operadores": [], "alertas": []}


# ----------------------------------------------------------------- utilidades
def log(*a):
    print(time.strftime("[%d/%m %H:%M:%S]"), *a, flush=True)


def sem_acento(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).upper()


def carregar_config():
    with open(CFG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    token = os.environ.get("ACESSORIAS_TOKEN") or cfg.get("token_api", "")
    cfg["token_api"] = token.strip()
    return cfg


def parse_data(v):
    """Aceita 'YYYY-MM-DD', 'YYYY-MM-DD HH:MM:SS' ou 'DD/MM/YYYY'. Retorna date ou None."""
    if not v:
        return None
    s = str(v).strip()
    if s.startswith("0000"):
        return None
    try:
        if "/" in s[:10]:
            return dt.datetime.strptime(s[:10], "%d/%m/%Y").date()
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def fim_do_mes(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def pascoa(ano):
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(ano, mes, dia)


def feriados(ano, cfg=None):
    """Dias sem expediente bancário nacional + datas extras do config (feriados estaduais/municipais).
    Fixos: 01/01, 21/04, 01/05, 07/09, 12/10, 02/11, 15/11, 20/11, 25/12.
    Móveis: segunda e terça de Carnaval, Sexta-feira Santa e Corpus Christi (sem expediente bancário)."""
    fixos = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)]
    dias = {dt.date(ano, m, d) for m, d in fixos}
    p = pascoa(ano)
    for delta in (-48, -47, -2, 60):
        dias.add(p + dt.timedelta(days=delta))
    for x in (cfg or {}).get("feriados_extras", []):
        d = parse_data(x)
        if d and d.year == ano:
            dias.add(d)
    return dias


def proximo_dia_util(d, cfg=None):
    """Se d cair em sábado, domingo ou feriado, devolve o próximo dia útil."""
    fer = feriados(d.year, cfg)
    while d.weekday() >= 5 or d in fer:
        d += dt.timedelta(days=1)
        if d.month == 1 and d.day == 1:
            fer = feriados(d.year, cfg)
    return d


# ------------------------------------------------------------------ API REST
class LimitadorTaxa:
    """A API permite 100 req/min (janela deslizante). Ficamos abaixo disso."""

    def __init__(self, por_minuto):
        self.max = por_minuto
        self.janela = deque()

    def aguardar(self):
        while True:
            agora = time.monotonic()
            while self.janela and agora - self.janela[0] > 60:
                self.janela.popleft()
            if len(self.janela) < self.max:
                self.janela.append(agora)
                return
            time.sleep(60 - (agora - self.janela[0]) + 0.05)


class Acessorias:
    def __init__(self, token, req_por_minuto=85):
        if not token:
            raise SystemExit("Token da API não configurado. Preencha 'token_api' no config.json.")
        self.token = token
        self.lim = LimitadorTaxa(req_por_minuto)

    def get(self, caminho, params=None, tentativas=4):
        url = API + caminho
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        for n in range(tentativas):
            self.lim.aguardar()
            req = urllib.request.Request(url, headers={
                "Authorization": "Bearer " + self.token,
                "Accept": "application/json",
                "User-Agent": "PainelFiscalTV/1.0",
            })
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    if r.status == 204:
                        return None
                    corpo = r.read().decode("utf-8", "replace").strip()
                    if not corpo:
                        return None
                    try:
                        return json.loads(corpo)
                    except json.JSONDecodeError:
                        return None  # mensagens tipo "Nenhum dado encontrado"
            except urllib.error.HTTPError as e:
                if e.code in (404, 204):
                    return None
                if e.code == 401:
                    raise RuntimeError("Token inválido ou expirado (HTTP 401). Gere um novo em Acessórias > engrenagem > API Token.")
                if e.code == 429 or e.code >= 500:
                    espera = 20 * (n + 1)
                    log(f"HTTP {e.code} em {caminho}; nova tentativa em {espera}s")
                    time.sleep(espera)
                    continue
                raise RuntimeError(f"HTTP {e.code} em {caminho}")
            except (urllib.error.URLError, TimeoutError) as e:
                espera = 15 * (n + 1)
                log(f"Falha de rede ({e}); nova tentativa em {espera}s")
                time.sleep(espera)
        raise RuntimeError(f"Sem resposta da API em {caminho}")

    @staticmethod
    def _lista(dados):
        if dados is None:
            return []
        if isinstance(dados, list):
            return [x for x in dados if isinstance(x, dict)]
        if isinstance(dados, dict):
            if "Entregas" in dados or "Identificador" in dados:
                return [dados]
            for k in ("data", "dados", "items", "Items"):
                if isinstance(dados.get(k), list):
                    return dados[k]
        return []

    @staticmethod
    def _deptos(e):
        deptos = {}
        for d in (e or {}).get("Departamentos") or []:
            if isinstance(d, dict) and (d.get("RespNome") or "").strip():
                deptos[str(d.get("ID"))] = {"nome": d["RespNome"].strip(), "email": (d.get("RespEmail") or "").strip()}
        return deptos

    def deptos_empresa(self, cnpj, ids):
        """Responsáveis por setor no cadastro de uma empresa (GET /companies/{cnpj}?departments=ids)."""
        dados = self._lista(self.get(f"/companies/{cnpj}/", {"departments": ids}))
        return self._deptos(dados[0] if dados else None)

    def empresas_ativas(self, com_deptos=None):
        todas, pagina = [], 1
        while pagina < 200:
            lote = self._lista(self.get("/companies/ListAll/", {"Pagina": pagina, "ativa": "S",
                                                                "departments": com_deptos or None}))
            if not lote:
                break
            todas.extend(lote)
            if len(lote) < 50:
                break
            pagina += 1
        vistos, unicas = set(), []
        for e in todas:
            ident = "".join(ch for ch in str(e.get("Identificador", "")) if ch.isdigit())
            if ident and ident not in vistos:
                vistos.add(ident)
                unicas.append({"cnpj": ident, "nome": e.get("Fantasia") or e.get("Razao") or ident,
                               "deptos": self._deptos(e)})
        return unicas

    def entregas(self, cnpj, ini, fim, deptos, situacao=None):
        saida, pagina, ultimo = [], 1, None
        while pagina <= 20:
            dados = self.get(f"/deliveries/{cnpj}/", {
                "DtInitial": ini.isoformat(), "DtFinal": fim.isoformat(),
                "department_id": deptos, "situation": situacao,
                "config": "S", "Pagina": pagina,
            })
            qtd = 0
            assinatura = []
            for emp in self._lista(dados):
                for ent in emp.get("Entregas") or []:
                    ent["_empresa"] = emp.get("Fantasia") or emp.get("Razao") or cnpj
                    ent["_cnpj"] = cnpj
                    saida.append(ent)
                    qtd += 1
                    assinatura.append(str((ent.get("Config") or {}).get("EntID") or ent.get("Nome")))
            if qtd == 0 or qtd < 50 or assinatura == ultimo:
                break
            ultimo = assinatura
            pagina += 1
        return saida

    def usuarios(self):
        todos, pagina = [], 1
        while pagina < 50:
            lote = self._lista(self.get("/users/ListAll/", {"Pagina": pagina, "Status": "0"}))
            if not lote:
                break
            todos.extend(lote)
            if len(lote) < 20:
                break
            pagina += 1
        return todos


# ----------------------------------------------------------- regras de negócio
def classificar(nome, regras):
    # espaços nas pontas permitem regras como " ISS" (casa "ISS Retido", não casa "EMISSÃO")
    n = " " + " ".join(sem_acento(nome).replace("-", " ").replace("/", " ").replace("_", " ").split()) + " "
    for r in regras:
        if any(sem_acento(x) in n for x in r.get("nao_contem", [])):
            continue
        if any(sem_acento(x) in n for x in r.get("contem", [])):
            return r["rotulo"]
    return None


def esta_concluida(ent):
    st = sem_acento(ent.get("Status"))
    if "DISPENS" in st or "ENTREG" in st or "ENT." in st or "CONCLU" in st:
        return True
    return parse_data(ent.get("EntDtEntrega")) is not None


def normalizar(ent, cfg):
    cat = classificar(ent.get("Nome", ""), cfg["obrigacoes"])
    if not cat:
        return None
    tecnico = parse_data(ent.get("EntDtPrazo"))
    legal = parse_data(ent.get("EntDtAtraso"))
    if cfg.get("vencimento", "legal") == "legal":
        venc = legal or tecnico
    else:
        venc = tecnico or legal
    if not venc:
        return None
    c = ent.get("Config") or {}
    resp_id = c.get("RespEntregaID") or c.get("RespPrazoID")
    resp_nome = c.get("RespEntrega") or ent.get("RespEntrega") or c.get("RespPrazo") or "Sem responsável"
    resp_email = c.get("RespEntregaEmail") or c.get("RespPrazoEmail") or ""
    # Usuários genéricos (ex.: "Time Fiscal"): a guia entregue por eles vai para o responsável
    # original da demanda (responsável pelo prazo), quando houver um.
    # Se o prazo também está com o usuário genérico, usa o responsável do setor na empresa
    # (cadastro da empresa no Acessórias > Departamentos).
    repassar = {sem_acento(x) for x in cfg.get("repassar_entregas_de", [])}
    generico = lambda nome, uid: sem_acento(nome) in repassar or str(uid or "") in repassar
    if repassar and generico(c.get("RespEntrega") or ent.get("RespEntrega") or "", c.get("RespEntregaID")):
        if c.get("RespPrazo") and not generico(c.get("RespPrazo"), c.get("RespPrazoID")):
            resp_id = c.get("RespPrazoID") or resp_id
            resp_nome = c.get("RespPrazo")
            resp_email = c.get("RespPrazoEmail") or ""
        else:
            d = (ent.get("_deptos") or {}).get(str(c.get("DptoID") or ""))
            if d and not generico(d["nome"], None):
                resp_nome, resp_email = d["nome"], d["email"]
                resp_id = (ent.get("_usuarios") or {}).get(d["email"].lower()) or sem_acento(d["nome"])
    return {
        "id": str(c.get("EntID") or f'{ent.get("_cnpj")}|{ent.get("Nome")}|{venc}|{ent.get("EntCompetencia", "")}'),
        "categoria": cat,
        "obrigacao": ent.get("Nome", ""),
        "empresa": ent.get("_empresa", ""),
        "vencimento": venc.isoformat(),
        "concluida": esta_concluida(ent),
        "status": ent.get("Status", ""),
        "resp_id": str(resp_id or sem_acento(resp_nome)),
        "resp_nome": resp_nome,
        "resp_email": resp_email,
    }


def mapa_fotos():
    """fotos/<id>.jpg, fotos/<email-antes-do-@>.jpg ou fotos/<nome>.jpg"""
    m = {}
    if os.path.isdir(FOTOS_DIR):
        for f in os.listdir(FOTOS_DIR):
            base, ext = os.path.splitext(f)
            if ext.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
                m[sem_acento(base).replace(" ", "").replace("_", "").replace("-", "")] = "fotos/" + urllib.parse.quote(f)
    return m


def achar_foto(fotos, op):
    chaves = [op["resp_id"], (op["resp_email"] or "").split("@")[0], op["resp_nome"], (op["resp_nome"] or "").split(" ")[0]]
    for k in chaves:
        k = sem_acento(k).replace(" ", "").replace("_", "").replace("-", "").replace(".", "")
        if k and k in fotos:
            return fotos[k]
    return None


def achar_som(nome):
    if os.path.isdir(SONS_DIR):
        for f in os.listdir(SONS_DIR):
            if os.path.splitext(f)[0].lower() == nome and os.path.splitext(f)[1].lower() in (".mp3", ".wav", ".ogg", ".m4a"):
                return "sons/" + urllib.parse.quote(f)
    return None


def montar_estado(itens, cfg, hoje=None):
    hoje = hoje or dt.date.today()
    ini_mes, fim_mes = hoje.replace(day=1), fim_do_mes(hoje)

    # Marcos (fechamento de cada mini meta) dentro do mês corrente.
    # Se o dia do marco cair em fim de semana ou feriado, o corte vai para o próximo dia útil,
    # igual à prorrogação dos vencimentos (ex.: marco 20 num domingo -> corte na segunda 21).
    # O último marco nunca passa do fim do mês, porque o painel só lê as guias do mês corrente.
    dias_marco = {min(int(d), fim_mes.day) for d in cfg.get("marcos_dia", [15, 20, 25, 31])} | {fim_mes.day}
    marcos = set()
    for d in dias_marco:
        m = hoje.replace(day=d)
        if cfg.get("marco_dia_util", True):
            m = min(proximo_dia_util(m, cfg), fim_mes)
        marcos.add(m)
    marcos = sorted(marcos)

    def no_marco(i, limite):
        v = dt.date.fromisoformat(i["vencimento"])
        if v < ini_mes:          # atrasadas de meses anteriores: entram só se abertas
            return not i["concluida"]
        return v <= limite

    meta_idx, meta_itens = None, []
    for idx, m in enumerate(marcos):
        dentro = [i for i in itens if no_marco(i, m)]
        if any(not i["concluida"] for i in dentro):
            meta_idx, meta_itens = idx, dentro
            break
    tudo_ok = meta_idx is None
    if tudo_ok:
        meta_idx = len(marcos) - 1
        meta_itens = [i for i in itens if no_marco(i, marcos[-1])]
    ate = marcos[meta_idx]
    anterior = marcos[meta_idx - 1] if meta_idx > 0 else None

    # Operadores
    fotos = mapa_fotos()
    ops = {}
    for i in meta_itens:
        op = ops.setdefault(i["resp_id"], {
            "id": i["resp_id"], "nome": i["resp_nome"], "resp_id": i["resp_id"], "resp_nome": i["resp_nome"],
            "resp_email": i["resp_email"], "pendentes": 0, "entregues": 0, "grupos": {},
        })
        if i["concluida"]:
            op["entregues"] += 1
        else:
            op["pendentes"] += 1
            k = (i["categoria"], i["vencimento"])
            g = op["grupos"].setdefault(k, {"categoria": i["categoria"], "vencimento": i["vencimento"], "qtd": 0})
            g["qtd"] += 1

    alerta_dias = int(cfg.get("alerta_dias_antes", 1))
    operadores, alertas = [], {}
    for op in ops.values():
        grupos = sorted(op["grupos"].values(), key=lambda g: (g["vencimento"], g["categoria"]))
        for g in grupos:
            g["dias"] = (dt.date.fromisoformat(g["vencimento"]) - hoje).days
        op["grupos"] = grupos
        op["total"] = op["pendentes"] + op["entregues"]
        op["foto"] = achar_foto(fotos, op)
        op["nome_curto"] = cfg.get("apelidos", {}).get(op["nome"], op["nome"])
        for k in ("resp_id", "resp_nome", "resp_email"):
            op.pop(k, None)
        operadores.append(op)

    for i in meta_itens:
        if i["concluida"]:
            continue
        dias = (dt.date.fromisoformat(i["vencimento"]) - hoje).days
        if dias <= alerta_dias:
            k = (i["vencimento"], i["categoria"], i["resp_id"])
            a = alertas.setdefault(k, {
                "vencimento": i["vencimento"], "dias": dias, "categoria": i["categoria"],
                "operador": cfg.get("apelidos", {}).get(i["resp_nome"], i["resp_nome"]), "qtd": 0, "empresas": [],
            })
            a["qtd"] += 1
            if len(a["empresas"]) < 6:
                a["empresas"].append(i["empresa"])

    ordem = cfg.get("ordem_operadores", "pendentes")
    if ordem == "nome":
        operadores.sort(key=lambda o: sem_acento(o["nome_curto"]))
    else:
        operadores.sort(key=lambda o: (o["pendentes"] == 0, -o["pendentes"], sem_acento(o["nome_curto"])))

    ignorar = {sem_acento(x) for x in cfg.get("ocultar_operadores", [])}
    operadores = [o for o in operadores if sem_acento(o["nome"]) not in ignorar]
    # Lista permitida: se preenchida, só esses operadores aparecem (por nome completo ou ID do usuário).
    permitidos = {sem_acento(x).strip() for x in cfg.get("mostrar_somente_operadores", []) if str(x).strip()}
    if permitidos:
        operadores = [o for o in operadores if sem_acento(o["nome"]).strip() in permitidos or str(o["id"]) in permitidos]

    total = len(meta_itens)
    entregues = sum(1 for i in meta_itens if i["concluida"])
    return {
        "hoje": hoje.isoformat(),
        "meta": {
            "chave": "concluido-" + hoje.strftime("%Y-%m") if tudo_ok else ate.isoformat(),
            "ate": ate.isoformat(),
            "desde": anterior.isoformat() if anterior else None,
            "numero": meta_idx + 1,
            "total_metas": len(marcos),
            "total": total,
            "entregues": entregues,
            "pendentes": total - entregues,
            "proxima_ate": marcos[meta_idx + 1].isoformat() if meta_idx + 1 < len(marcos) else None,
            "mes_concluido": tudo_ok,
        },
        "operadores": operadores,
        "alertas": sorted(alertas.values(), key=lambda a: (a["dias"], -a["qtd"])),
        "tela": {
            "titulo": cfg.get("titulo", "Metas Fiscais"),
            "cards_por_tela": int(cfg.get("cards_por_tela", 8)),
            "segundos_por_tela": int(cfg.get("segundos_por_tela", 20)),
            "repetir_som_alerta_min": int(cfg.get("repetir_som_alerta_min", 60)),
        },
        "sons": {"meta": achar_som("meta"), "alerta": achar_som("alerta"), "operador": achar_som("operador")},
    }


# --------------------------------------------------------------- atualização
def coletar(cfg):
    api = Acessorias(cfg["token_api"], int(cfg.get("requisicoes_por_minuto", 85)))
    hoje = dt.date.today()
    ini_mes, fim_mes = hoje.replace(day=1), fim_do_mes(hoje)
    deptos = ",".join(str(x) for x in cfg.get("departamentos", [18]))
    meses_atraso = int(cfg.get("meses_atrasadas", 1))

    repassa = bool(cfg.get("repassar_entregas_de"))
    empresas = api.empresas_ativas(com_deptos=deptos if repassa else None)
    if repassa:
        log(f"{sum(1 for e in empresas if e['deptos'])} empresas com responsável de setor no cadastro")
    usuarios = {}
    if repassa:
        try:
            usuarios = {str(u.get("email") or "").strip().lower(): str(u.get("id"))
                        for u in api.usuarios() if u.get("email") and u.get("id")}
        except RuntimeError as e:
            log(f"Usuários: {e}")
    log(f"{len(empresas)} empresas ativas")
    itens, vistos = [], set()
    for n, emp in enumerate(empresas, 1):
        with LOCK:
            ESTADO["progresso"] = {"feitas": n, "total": len(empresas)}
        janelas = [(ini_mes, fim_mes, None)]
        ref = ini_mes
        for _ in range(meses_atraso):   # pendências atrasadas de meses anteriores
            ref_fim = ref - dt.timedelta(days=1)
            ref = ref_fim.replace(day=1)
            janelas.append((ref, ref_fim, "pending"))
        for ini, fim, sit in janelas:
            try:
                for ent in api.entregas(emp["cnpj"], ini, fim, deptos, sit):
                    c = ent.get("Config") or {}
                    if repassa and not emp.get("deptos") and not emp.get("_deptos_lidos") and \
                            classificar(ent.get("Nome", ""), cfg["obrigacoes"]) and \
                            {sem_acento(c.get("RespEntrega") or ""), sem_acento(c.get("RespPrazo") or "")} & \
                            {sem_acento(x) for x in cfg.get("repassar_entregas_de", [])}:
                        emp["_deptos_lidos"] = True
                        try:
                            emp["deptos"] = api.deptos_empresa(emp["cnpj"], deptos)
                        except RuntimeError as e:
                            log(f"Setores de {emp['nome']}: {e}")
                    ent["_deptos"], ent["_usuarios"] = emp.get("deptos") or {}, usuarios
                    it = normalizar(ent, cfg)
                    if it and it["id"] not in vistos:
                        vistos.add(it["id"])
                        itens.append(it)
            except RuntimeError as e:
                if "401" in str(e):
                    raise
                log(f"Empresa {emp['nome']}: {e}")
    if repassa:
        gen = {sem_acento(x) for x in cfg.get("repassar_entregas_de", [])}
        log(f"{sum(1 for i in itens if sem_acento(i['resp_nome']) in gen)} guias ainda com usuário genérico")
    return itens


def dados_demo(cfg):
    random.seed(7)
    hoje = dt.date.today()
    nomes = ["Pablo Souza", "Ana Lima", "Bruno Reis", "Carla Mendes", "Diego Alves", "Elisa Prado", "Fábio Nunes"]
    vencs = [("ICMS", 8), ("ISSQN", 8), ("ISSQN", 10), ("ISSQN", 12), ("ISSQN", 15), ("DAS", 20), ("PIS/COFINS", 25), ("IRPJ/CSLL", 30)]
    itens, k = [], 0
    for nome in nomes:
        for cat, dia in vencs:
            for _ in range(random.randint(1, 9)):
                v = hoje.replace(day=min(dia, fim_do_mes(hoje).day))
                feito = random.random() < (0.65 if v > hoje + dt.timedelta(days=2) else 0.8)
                k += 1
                itens.append({"id": str(k), "categoria": cat, "obrigacao": cat, "empresa": f"Cliente {k} Ltda",
                              "vencimento": v.isoformat(), "concluida": feito, "status": "",
                              "resp_id": nome, "resp_nome": nome, "resp_email": ""})
    # alguns casos de alerta para a demonstração: vence amanhã e atrasada do mês anterior
    for nome, cat, v, q in [(nomes[0], "ISSQN", hoje + dt.timedelta(days=1), 3),
                            (nomes[2], "ICMS", hoje.replace(day=1) - dt.timedelta(days=5), 1)]:
        for _ in range(q):
            k += 1
            itens.append({"id": str(k), "categoria": cat, "obrigacao": cat, "empresa": f"Cliente {k} Ltda",
                          "vencimento": v.isoformat(), "concluida": False, "status": "",
                          "resp_id": nome, "resp_nome": nome, "resp_email": ""})
    return itens


def ciclo_atualizacao(cfg, demo=False):
    intervalo = int(cfg.get("atualizar_a_cada_min", 60)) * 60
    while True:
        inicio = time.time()
        with LOCK:
            ESTADO["status_coleta"] = "atualizando"
        try:
            itens = dados_demo(cfg) if demo else coletar(cfg)
            novo = montar_estado(itens, cfg)
            agora = dt.datetime.now()
            novo.update({
                "status": "ok", "mensagem": "",
                "atualizado_em": agora.isoformat(timespec="seconds"),
                "proxima_atualizacao": (agora + dt.timedelta(seconds=intervalo)).isoformat(timespec="seconds"),
                "status_coleta": "ok", "demo": demo,
            })
            with LOCK:
                ESTADO.clear()
                ESTADO.update(novo)
            if not demo:
                with open(CACHE_PATH, "w", encoding="utf-8") as f:
                    json.dump({"itens": itens, "salvo_em": novo["atualizado_em"]}, f, ensure_ascii=False)
            log(f"Atualizado: {len(itens)} guias | meta {novo['meta']['numero']} até {novo['meta']['ate']} | "
                f"{novo['meta']['entregues']}/{novo['meta']['total']} entregues | {len(novo['alertas'])} alertas")
        except Exception as e:  # mantém os últimos dados na tela
            log("ERRO na atualização:", e)
            with LOCK:
                ESTADO["status_coleta"] = "erro"
                ESTADO["mensagem"] = f"Falha ao atualizar: {e}"
                ESTADO["proxima_atualizacao"] = (dt.datetime.now() + dt.timedelta(minutes=10)).isoformat(timespec="seconds")
            time.sleep(600)
            continue
        time.sleep(max(60, intervalo - (time.time() - inicio)))


def recarregar_cache(cfg):
    """Mostra a última foto dos dados enquanto a 1ª coleta roda (útil após reiniciar o PC)."""
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            c = json.load(f)
        est = montar_estado(c["itens"], cfg)
        est.update({"status": "ok", "atualizado_em": c["salvo_em"], "status_coleta": "atualizando",
                    "mensagem": "Exibindo dados da última atualização enquanto busca os novos..."})
        with LOCK:
            ESTADO.clear()
            ESTADO.update(est)
    except Exception:
        pass


# ---------------------------------------------------------------- servidor web
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=WEB_DIR, **k)

    def log_message(self, *a):
        pass

    def translate_path(self, path):
        p = urllib.parse.unquote(urllib.parse.urlparse(path).path)
        for prefixo, pasta in (("/fotos/", FOTOS_DIR), ("/sons/", SONS_DIR)):
            if p.startswith(prefixo):
                nome = os.path.basename(p[len(prefixo):])
                return os.path.join(pasta, nome)
        return super().translate_path(path)

    def do_GET(self):
        if self.path.startswith("/api/estado") or self.path.startswith("/estado.json"):
            with LOCK:
                corpo = json.dumps(ESTADO, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)
            return
        return super().do_GET()


# ------------------------------------------------------------------- comandos
def cmd_listar_obrigacoes(cfg):
    api = Acessorias(cfg["token_api"], int(cfg.get("requisicoes_por_minuto", 85)))
    hoje = dt.date.today()
    deptos = ",".join(str(x) for x in cfg.get("departamentos", [18]))
    empresas = api.empresas_ativas()
    amostra = empresas[: int(cfg.get("amostra_listagem", 60))]
    print(f"Lendo obrigações de {len(amostra)} de {len(empresas)} empresas...")
    contagem = {}
    for emp in amostra:
        for ent in api.entregas(emp["cnpj"], hoje.replace(day=1), fim_do_mes(hoje), deptos):
            n = ent.get("Nome", "?")
            contagem[n] = contagem.get(n, 0) + 1
    print("\n   QTD  OBRIGAÇÃO                                       -> CATEGORIA NO PAINEL")
    for n, q in sorted(contagem.items(), key=lambda x: -x[1]):
        print(f"{q:6d}  {n[:46]:46s}  -> {classificar(n, cfg['obrigacoes']) or '(fora do painel)'}")


def cmd_ver_datas(cfg):
    """Mostra prazo técnico x prazo legal de algumas entregas, para conferir com a tela do Acessórias."""
    api = Acessorias(cfg["token_api"], int(cfg.get("requisicoes_por_minuto", 85)))
    hoje = dt.date.today()
    deptos = ",".join(str(x) for x in cfg.get("departamentos", [18]))
    mostradas = 0
    print(f"{'EMPRESA':28s} {'OBRIGACAO':32s} {'EntDtPrazo':11s} {'EntDtAtraso':11s} STATUS")
    for emp in api.empresas_ativas():
        for ent in api.entregas(emp["cnpj"], hoje.replace(day=1), fim_do_mes(hoje), deptos):
            if not classificar(ent.get("Nome", ""), cfg["obrigacoes"]):
                continue
            print(f"{str(ent.get('_empresa'))[:27]:28s} {str(ent.get('Nome'))[:31]:32s} "
                  f"{str(ent.get('EntDtPrazo'))[:10]:11s} {str(ent.get('EntDtAtraso'))[:10]:11s} {ent.get('Status')}")
            mostradas += 1
            if mostradas >= 25:
                return


def cmd_gerar_site(cfg, destino):
    """Modo nuvem (GitHub Actions): lê o Acessórias uma vez e gera a pasta do site com estado.json."""
    import shutil
    if os.path.isdir(destino):
        shutil.rmtree(destino)
    shutil.copytree(WEB_DIR, destino)
    for pasta in (FOTOS_DIR, SONS_DIR):
        if os.path.isdir(pasta):
            shutil.copytree(pasta, os.path.join(destino, os.path.basename(pasta)))
    itens = coletar(cfg)
    est = montar_estado(itens, cfg)
    for a in est["alertas"]:
        a.pop("empresas", None)          # o site é público: não publica nome de clientes
    agora = dt.datetime.now()
    intervalo = int(cfg.get("atualizar_a_cada_min", 60))
    est.update({"status": "ok", "mensagem": "", "status_coleta": "ok", "demo": False,
                "atualizado_em": agora.isoformat(timespec="seconds"),
                "proxima_atualizacao": (agora + dt.timedelta(minutes=intervalo)).isoformat(timespec="seconds")})
    with open(os.path.join(destino, "estado.json"), "w", encoding="utf-8") as f:
        json.dump(est, f, ensure_ascii=False)
    log(f"Site gerado em {destino}: {len(itens)} guias | meta {est['meta']['numero']} até {est['meta']['ate']} | "
        f"{est['meta']['entregues']}/{est['meta']['total']} entregues")


def cmd_testar(cfg):
    api = Acessorias(cfg["token_api"])
    print("Empresas ativas:", len(api.empresas_ativas()))
    us = api.usuarios()
    print("Usuários ativos:", len(us))
    for u in us:
        print(f"  {u.get('id')}  {u.get('nome')}  <{u.get('email')}>")


def ip_local():
    import socket
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(("8.8.8.8", 80))   # não envia nada; só descobre a placa de rede usada
        ip = sk.getsockname()[0]
        sk.close()
        return ip
    except OSError:
        return "IP-DESTE-PC"


def main():
    cfg = carregar_config()
    args = set(sys.argv[1:])
    if "--listar-obrigacoes" in args:
        return cmd_listar_obrigacoes(cfg)
    if "--testar" in args:
        return cmd_testar(cfg)
    if "--ver-datas" in args:
        return cmd_ver_datas(cfg)
    if "--gerar-site" in sys.argv:
        i = sys.argv.index("--gerar-site")
        destino = sys.argv[i + 1] if len(sys.argv) > i + 1 else "_site"
        if os.environ.get("GITHUB_ACTIONS") and json.load(open(CFG_PATH, encoding="utf-8")).get("token_api"):
            raise SystemExit("ATENCAO: o config.json do repositorio tem token. Apague o token do arquivo e use o segredo ACESSORIAS_TOKEN.")
        if not cfg["token_api"]:
            raise SystemExit("Segredo ACESSORIAS_TOKEN não configurado no GitHub.")
        return cmd_gerar_site(cfg, destino)
    demo = "--demo" in args or cfg.get("modo_demo", False)
    if not demo and not cfg["token_api"]:
        raise SystemExit("Preencha 'token_api' no config.json (ou rode com --demo para ver a tela com dados fictícios).")
    if not demo:
        recarregar_cache(cfg)
    threading.Thread(target=ciclo_atualizacao, args=(cfg, demo), daemon=True).start()
    porta = int(cfg.get("porta", 8080))
    srv = ThreadingHTTPServer(("0.0.0.0", porta), Handler)
    ip = ip_local()
    log(f"Painel no ar neste PC: http://localhost:{porta}")
    log("=" * 60)
    log(f"  ENDERECO PARA DIGITAR NA TV:  http://{ip}:{porta}")
    log("=" * 60)
    log("Deixe esta janela aberta (pode minimizar). Fechar = painel para de atualizar.")
    srv.serve_forever()


if __name__ == "__main__":
    main()
