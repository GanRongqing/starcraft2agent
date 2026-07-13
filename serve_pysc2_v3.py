#!/usr/bin/env python3
"""pysc2 Adapter with micro — self-contained."""
import argparse, json, queue, threading, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse

# ── Initialize absl FLAGS before pysc2 imports ────────────────
import absl.flags as _absl_flags
try:
    _absl_flags.FLAGS([""])
except _absl_flags._exceptions.IllegalFlagValueError:
    pass

from pysc2.env import sc2_env
from pysc2.lib import actions as A
from pysc2.lib import features
import sc2_micro_inline

@dataclass
class S:
    L: threading.RLock = field(default_factory=threading.RLock)
    q: queue.Queue = field(default_factory=queue.Queue)
    ok: bool = False; end: bool = False; res: str = None
    t: str = "0:00"; gl: int = 0; obs: str = ""
    la: List[str] = field(default_factory=list)
    rs: Dict[str,int] = field(default_factory=dict)
    ds: Dict[str,Any] = field(default_factory=dict)
    w: bool = True; lr: Any = None; pq: int = 0; cc: int = 0
    def sn(self): return {"started":self.ok,"ended":self.end,"result":self.res,"game_time":self.t,"pending_queue":self.pq,"waiting_for_command":self.w,"last_apply_result":self.lr,"resource_snapshot":dict(self.rs),"derived_signals":dict(self.ds),"legal_actions":list(self.la)}

def _obs(obs, s):
    p = obs.observation.player
    m, v = int(p.minerals), int(p.vespene)
    su, sc = int(p.food_used), int(p.food_cap)
    sl = max(0, sc - su)
    ru = obs.observation.raw_units
    mc = hc = bc = ib = fc = 0; ev = 0
    for u in ru:
        if u.alliance == 1:
            uid = u.unit_type
            if uid == 48: mc += 1
            elif uid == 56: hc += 1
            elif uid == 21: bc += 1; ib += (1 if getattr(u,"order_length",1)==0 else 0)
            elif uid == 27: fc += 1
        elif u.alliance == 4:
            if uid in (104,106,110,108,111,115): ev += 1
    return chr(10).join([
        "[Info]", "Race: Terran", f"Time: {s.t}", "",
        "[Resources]", f"Minerals: {m}", f"Vespene: {v}",
        f"Supply: {su}/{sc}", f"SupplyUsed: {su}", f"SupplyCap: {sc}", f"SupplyLeft: {sl}",
        f"MarineCount: {mc}", "",
        "[My Structures]", f"Barracks: {bc}", f"IdleBarracks: {ib}", "",
        "[Derived Signals]", f"SupplyBlockRisk: {chr(39)}high{chr(39)} if sl<=2 else {chr(39)}low{chr(39)}",
        f"EnemyArmyVisible: {ev}",
        f"hellion_count: {hc}", f"factory_total: {fc}", "",
        "[Recent Executor State]", f"GameLoop: {s.gl}"
    ])

def _parse(tx, tp):
    l = (tx or "").lower()
    if tp == "NO_OP" or "do nothing" in l: return "no_op"
    if "scv" in l and "train" in l: return "train_scv"
    if "marine" in l and "train" in l: return "train_marine"
    if "hellion" in l and "train" in l: return "train_hellion"
    if "supply depot" in l: return "build_supply"
    if "barracks" in l: return "build_barracks"
    if "refinery" in l or "vespene" in l: return "build_refinery"
    if "factory" in l: return "build_factory"
    if "scout" in l: return "scout"
    if "defend" in l or "pull" in l: return "defend"
    if "rally" in l: return "rally"
    if "push through" in l: return "push"
    if "enemy base" in l or "visible enemy" in l: return "atk_base"
    if "attack" in l: return "attack"
    return None

def _la(mc, hc, mm, vv, sl):
    a = ["Do nothing for one macro step"]
    if sl > 0 and mm >= 50: a.append("Train 1 SCV at an idle Command Center")
    if sl <= 2 and mm >= 100: a.append("Build 1 Supply Depot near the main base")
    if mm >= 150: a.append("Build 1 Barracks near the main base")
    if sl > 0 and mm >= 50: a.append("Train 1 Marine at an idle Barracks")
    if mm >= 75: a.append("Build 1 Refinery on a nearby Vespene Geyser")
    if mm >= 150 and vv >= 100: a.append("Build 1 Factory near the main base")
    if sl > 0 and mm >= 100: a.append("Train 1 Hellion at an idle Factory")
    if mc >= 4 or hc >= 1:
        a.append("Attack the enemy start location with the standing army")
        a.append("Push through to the enemy start location with the standing army")
        a.append("Attack visible enemy structures at the enemy base objective with the standing army")
    a.append("Send 1 SCV to scout the enemy start location")
    a.append("Pull 4 SCVs to defend the main base")
    return a

def _exec(obs, op, s):
    ru = list(obs.observation.raw_units)
    pu = [u for u in ru if u.alliance == 1]
    eu = [u for u in ru if u.alliance == 4]
    es = [u for u in eu if u.unit_type >= 130]
    m = obs.observation.player.minerals
    v = obs.observation.player.vespene
    sl = max(0, obs.observation.player.food_cap - obs.observation.player.food_used)
    def idle(tid): return next((u for u in pu if u.unit_type==tid and getattr(u,"order_length",1)==0), None)
    def scv(): return next((u for u in pu if u.unit_type==45), None)
    if op == "no_op": return {"ok":True,"op":"no_op","status":"accepted"}
    if op == "train_scv":
        cc = idle(18) or idle(36) or idle(130)
        if not cc: return {"ok":False,"reason":"no_idle_cc"}
        if m<50 or sl<1: return {"ok":False,"reason":"cannot_afford"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Train_SCV_quick("now"))
        return {"ok":True,"op":"train_scv","status":"accepted"}
    if op == "train_marine":
        rax = idle(21)
        if not rax: return {"ok":False,"reason":"no_idle_barracks"}
        if m<50 or sl<1: return {"ok":False,"reason":"cannot_afford"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Train_Marine_quick("now"))
        return {"ok":True,"op":"train_marine","status":"accepted"}
    if op == "train_hellion":
        fac = idle(27)
        if not fac: return {"ok":False,"reason":"no_idle_factory"}
        if m<100 or sl<1: return {"ok":False,"reason":"cannot_afford"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Train_Hellion_quick("now"))
        return {"ok":True,"op":"train_hellion","status":"accepted"}
    if op == "build_supply":
        if m<100: return {"ok":False,"reason":"cannot_afford"}
        if not scv(): return {"ok":False,"reason":"no_scv"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Build_SupplyDepot_screen("now",(32,32)))
        return {"ok":True,"op":"build_supply","status":"accepted"}
    if op == "build_barracks":
        if m<150: return {"ok":False,"reason":"cannot_afford"}
        if not scv(): return {"ok":False,"reason":"no_scv"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Build_Barracks_screen("now",(35,35)))
        return {"ok":True,"op":"build_barracks","status":"accepted"}
    if op == "build_refinery":
        if m<75: return {"ok":False,"reason":"cannot_afford"}
        if not scv(): return {"ok":False,"reason":"no_scv"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Build_Refinery_screen("now",(28,28)))
        return {"ok":True,"op":"build_refinery","status":"accepted"}
    if op == "build_factory":
        if m<150 or v<100: return {"ok":False,"reason":"cannot_afford"}
        if not scv(): return {"ok":False,"reason":"no_scv"}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Build_Factory_screen("now",(38,38)))
        return {"ok":True,"op":"build_factory","status":"accepted"}
    if op in ("attack","atk_base","push","rally"):
        army = [u for u in pu if u.unit_type in {48,56,49,57}]
        if not army: return {"ok":False,"reason":"no_army"}
        if eu:
            obs = sc2_micro_inline.execute(obs, army, eu, es)
            return {"ok":True,"op":op,"status":"accepted","mode":"micro_kite","army":len(army)}
        obs = obs.raw_step(A.RAW_FUNCTIONS.Attack_pt("now",(1,1)))
        return {"ok":True,"op":op,"status":"accepted","mode":"a_move"}
    return {"ok":False,"op":op,"reason":"unknown"}

def game(sh, mn, er_s, df_s, mx):
    import absl.flags as _flags
    if not _flags.FLAGS.is_parsed():
        _flags.FLAGS([''])
    dm = {"very_easy":sc2_env.Difficulty.very_easy,"easy":sc2_env.Difficulty.easy}
    df = dm.get(df_s, sc2_env.Difficulty.very_easy)
    er = {"zerg":sc2_env.Race.zerg}.get(er_s, sc2_env.Race.zerg)
    with sc2_env.SC2Env(map_name=mn, players=[sc2_env.Agent(sc2_env.Race.terran),sc2_env.Bot(er,df)], agent_interface_format=sc2_env.AgentInterfaceFormat(feature_dimensions=sc2_env.Dimensions(screen=84,minimap=64),use_raw_units=True,use_unit_counts=True), step_mul=8,game_steps_per_episode=0,visualize=False) as env:
        sh.ok=True; sh.end=False; obs=env.reset()[0]; i=0
        while not obs.last() and i<mx:
            i+=1; sh.gl=i*8
            with sh.L: sh.obs=_obs(obs,sh)
            cmd=None
            with sh.L:
                if not sh.q.empty():
                    try: cmd=sh.q.get_nowait()
                    except queue.Empty: pass
            if cmd:
                r=_exec(obs,cmd["op"],sh)
                with sh.L: sh.lr=r
                obs=env.step([])[0]; i+=1
                with sh.L:
                    sh.obs=_obs(obs,sh)
                    mm=int(obs.observation.player.minerals); vv=int(obs.observation.player.vespene)
                    su=int(obs.observation.player.food_used); sc=int(obs.observation.player.food_cap)
                    mc=sum(1 for u in obs.observation.raw_units if u.alliance==1 and u.unit_type==48)
                    hc=sum(1 for u in obs.observation.raw_units if u.alliance==1 and u.unit_type==56)
                    sh.rs={"minerals":mm,"vespene":vv,"supply_used":su,"supply_cap":sc,"supply_left":max(0,sc-su),"marine_count":mc}
                    sh.ds={"hellion_count":hc,"factory_total":sum(1 for u in obs.observation.raw_units if u.alliance==1 and u.unit_type==27)}
                    sh.la=_la(mc,hc,mm,vv,max(0,sc-su))
            else: obs=env.step([])[0]
        sh.end=True; sh.res=sh.res or "Timeout"

def make_app(sh):
    ap=FastAPI(title="pysc2")
    @ap.get("/obs",response_class=PlainTextResponse)
    def o(): return sh.obs
    @ap.get("/legal_actions")
    def la_api(): return list(sh.la)
    @ap.get("/status")
    def st(): return sh.sn()
    @ap.post("/apply")
    def aply(p:Dict[str,Any]):
        ac=p.get("action",p); op=_parse(str(ac.get("action_text","")),str(ac.get("action_type","NO_OP")))
        if not op: raise HTTPException(400)
        with sh.L: sh.cc+=1; sh.q.put({"op":op,"action_text":ac.get("action_text",""),"command_id":sh.cc}); sh.pq=sh.q.qsize()
        return {"ok":True,"queued":True,"command":{"op":op},"pending_queue":sh.pq}
    return ap

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--host",default="0.0.0.0"); p.add_argument("--port",type=int,default=9200)
    p.add_argument("--map",default="Simple64"); p.add_argument("--enemy-race",default="zerg")
    p.add_argument("--enemy-difficulty",default="very_easy"); p.add_argument("--max-steps",type=int,default=800)
    a=p.parse_args(); sh=S(); application=make_app(sh)
    th=threading.Thread(target=lambda:uvicorn.run(application,host=a.host,port=a.port,log_level="info"),daemon=True)
    th.start(); time.sleep(1); print(f"pysc2 ready on port {a.port}")
    game(sh,a.map,a.enemy_race,a.enemy_difficulty,a.max_steps); print("Game ended")

if __name__=="__main__": main()
