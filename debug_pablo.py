# Diagnóstico temporário: lista as guias DAS do Pablo na meta atual (sem nome/CNPJ de cliente).
import hashlib, painel
cfg = painel.carregar_config()
brutos = {}
orig = painel.normalizar
def wrap(ent, c):
    it = orig(ent, c)
    if it:
        brutos[it["id"]] = ent
    return it
painel.normalizar = wrap
itens = painel.coletar(cfg)
est = painel.montar_estado(itens, cfg)
m = est["meta"]
print(f"META {m['numero']} desde {m['desde']} ate {m['ate']}")
for o in est["operadores"]:
    if "PABLO" in painel.sem_acento(o["nome"]):
        print("CARD", o["nome"], o["id"], "pend", o["pendentes"], "ent", o["entregues"], o["grupos"])
import datetime as dt
ini = dt.date.today().replace(day=1)
for i in sorted(itens, key=lambda x: x["vencimento"]):
    if i["categoria"] != "DAS":
        continue
    e = brutos[i["id"]]; c = e.get("Config") or {}
    if "PABLO" not in painel.sem_acento(i["resp_nome"]) and "PABLO" not in painel.sem_acento(str(c.get("RespPrazo"))):
        continue
    emp = hashlib.sha256(str(e.get("_cnpj")).encode()).hexdigest()[:6]
    print("ITEM", f"emp={emp}", f"id={i['id']}", f"nome={e.get('Nome')!r}", f"comp={e.get('EntCompetencia')}",
          f"prazo={e.get('EntDtPrazo')}", f"legal={e.get('EntDtAtraso')}", f"entrega={e.get('EntDtEntrega')}",
          f"status={e.get('Status')!r}", f"concl={i['concluida']}", f"painel={i['resp_nome']}",
          f"RespPrazo={c.get('RespPrazo')}", f"RespEntrega={c.get('RespEntrega')}", f"dpto={c.get('DptoID')}",
          f"tipo={c.get('Tipo') or c.get('EntTipo')}", f"antes_do_mes={i['vencimento'] < ini.isoformat()}")
