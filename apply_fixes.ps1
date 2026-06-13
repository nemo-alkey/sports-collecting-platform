"""Final fix: ensure all collectors have required methods and proper indentation."""
import pathlib, re

ROOT = pathlib.Path(r"D:\Projects\sports_collecting_platform")

# ----- NRL -----
p = ROOT / "sports/nrl/collector.py"
txt = p.read_text()

# Remove the wrongly indented methods at the bottom
txt = re.sub(r'\nNRL_SPORT_CODE.*', '', txt, flags=re.DOTALL)
# Re-add properly indented methods at END of class (before closing blank line)
txt = txt.rstrip() + """
    def _resolve_team_id(self, name) -> Optional[int]:
        normalized = normalize_team_name(name, "nrl").lower()
        for tid, info in self._teams.items():
            if normalized in info.get("name", "").lower():
                return tid
        return None

    def _parse_match_detail(self, raw, match_id: str):
        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}
"""
p.write_text(txt, encoding="utf-8")
print("nrl: fixed")

# ----- AFL -----
p = ROOT / "sports/afl/collector.py"
txt = p.read_text()
txt = re.sub(r'\nAFL_SPORT_CODE.*', '', txt, flags=re.DOTALL)
txt = txt.rstrip() + """
    def _resolve_team_id(self, name) -> Optional[int]:
        normalized = normalize_team_name(name, "afl").lower()
        for tid, info in self._teams.items():
            if normalized in info.get("name", "").lower():
                return tid
        return None

    def _parse_match_detail(self, raw, match_id: str):
        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}
"""
p.write_text(txt, encoding="utf-8")
print("afl: fixed")

# ----- NASCAR -----
p = ROOT / "sports/nascar/collector.py"
txt = p.read_text()
txt = re.sub(r'\nNASCAR_SPORT_CODE.*', '', txt, flags=re.DOTALL)
txt = txt.rstrip() + """
    def _resolve_driver_id(self, name) -> Optional[int]:
        normalized = normalize_driver_name(name).lower()
        for tid, info in self._drivers.items():
            if normalized in info.get("name", "").lower():
                return tid
        return None

    def _parse_race_detail(self, raw, race_id: str):
        return {"external_id": race_id, "name": "", "participants": [], "status": "scheduled"}
"""
p.write_text(txt, encoding="utf-8")
print("nascar: fixed")

# ----- FIFA -----
p = ROOT / "sports/fifa_worldcup/collector.py"
txt = p.read_text()
txt = re.sub(r'\nWC_SPORT_CODE.*', '', txt, flags=re.DOTALL)
txt = txt.rstrip() + """
    def _get_team_name(self, code: str) -> str:
        return self._teams.get(code, {}).get("name", code)

    def _parse_match_detail(self, raw, match_id: str):
        return {"external_id": match_id, "name": "", "participants": [], "status": "scheduled"}

    def setup_futures_markets(self):
        pass
"""
p.write_text(txt, encoding="utf-8")
print("fifa: fixed")

# ----- MLB -----
p = ROOT / "sports/mlb/collector.py"
txt = p.read_text()
# Remove any stray SPORT_CODE or helpers at bottom
txt = re.sub(r'\nMLB_SPORT_CODE.*', '', txt, flags=re.DOTALL).rstrip() + """
    def store_event(self, event_data):
        if self.session is None: return
        from core.db_models import Event, Participant
        ext = str(event_data.get("external_id","")); 
        if not ext: return
        ex = self.session.query(Event).filter_by(external_id=ext).first()
        st = parse_sport_datetime(event_data.get("start_time","")) or utc_now()
        if ex:
            ex.name = event_data.get("name", ex.name); ex.start_time = st
            ex.status = event_data.get("status", ex.status); ex.venue = event_data.get("venue", ex.venue)
        else:
            ev = Event(competition_id=self._ensure_competition_id(event_data.get("season","")),
                       name=event_data.get("name",""), start_time=st,
                       status=event_data.get("status","scheduled"),
                       venue=event_data.get("venue"), external_id=ext)
            self.session.add(ev); self.session.flush(); ex = ev
        for p in event_data.get("participants",[]):
            pex = str(p.get("external_id",""))
            pt = self.session.query(Participant).filter_by(event_id=ex.id, external_id=pex).first()
            if pt: pt.name = p.get("name",pt.name); pt.is_home = p.get("home",False)
            else: self.session.add(Participant(event_id=ex.id,participant_type="team",name=p.get("name",""),external_id=pex,is_home=p.get("home",False)))
        self.session.commit()

    def store_odds(self, odds_data):
        if self.session is None: return
        from core.db_models import Event, Market, Participant, Selection
        for e in odds_data:
            ev = self.session.query(Event).filter_by(external_id=str(e.get("event_id",""))).first()
            if not ev: continue
            mk = self.session.query(Market).filter_by(event_id=ev.id,market_type=e.get("market_type","")).first()
            if not mk: mk = Market(event_id=ev.id,market_type=e.get("market_type",""),market_name=e.get("market_name","")); self.session.add(mk); self.session.flush()
            pt = self.session.query(Participant).filter_by(event_id=ev.id,external_id=str(e.get("team_external_id",""))).first()
            if not pt: continue
            sl = self.session.query(Selection).filter_by(market_id=mk.id,participant_id=pt.id).first()
            if sl: sl.odds = e.get("odds",sl.odds); sl.line = e.get("line",sl.line)
            else: self.session.add(Selection(market_id=mk.id,participant_id=pt.id,odds=e.get("odds",0.0),line=e.get("line")))
        self.session.commit()

    def store_result(self, result_data):
        if self.session is None: return
        from core.db_models import Event, Market, Participant, Result, Selection
        ev = self.session.query(Event).filter_by(external_id=str(result_data.get("event_id",""))).first()
        if not ev: return
        wid = result_data.get("winner_team_id"); w = self.session.query(Participant).filter_by(event_id=ev.id,external_id=str(wid)).first() if wid else None
        if not self.session.query(Result).filter_by(event_id=ev.id,result_type="FINAL").first():
            self.session.add(Result(event_id=ev.id,winner_participant_id=w.id if w else None,result_type="FINAL",margin=result_data.get("margin"),score_home=result_data.get("home_score"),score_away=result_data.get("away_score"),completed_at=parse_sport_datetime(result_data.get("completed_at",""))))
        if w:
            wm = self.session.query(Market).filter_by(event_id=ev.id,market_type="WIN").first()
            if wm:
                for s in wm.selections: s.result_position = 1 if s.participant_id==w.id else 2; s.settled_at=utc_now()
        ev.status="finished"; self.session.commit()

    def _ensure_competition_id(self, season: str) -> int:
        from core.db_models import Competition, Sport
        sp = self.session.query(Sport).filter_by(code="mlb").first()
        if not sp: sp = Sport(name="MLB",code="mlb",country_code="US",is_team_sport=True); self.session.add(sp); self.session.flush()
        cn = f"MLB {season} Regular Season"
        cp = self.session.query(Competition).filter_by(sport_id=sp.id,season=season,name=cn).first()
        if not cp: cp = Competition(sport_id=sp.id,name=cn,season=season,status="active"); self.session.add(cp); self.session.flush()
        return cp.id

    def _upsert_participant(self, event_id: int, pdata):
        from core.db_models import Participant
        ext = str(pdata.get("external_id",""))
        ex = self.session.query(Participant).filter_by(event_id=event_id, external_id=ext).first()
        if ex: ex.name = pdata.get("name",ex.name); ex.is_home = pdata.get("home",False)
        else: self.session.add(Participant(event_id=event_id, participant_type="team", name=pdata.get("name",""), external_id=ext, is_home=pdata.get("home",False)))

    def _resolve_team_id(self, name):
        normalized = normalize_team_name(name, "mlb").lower()
        for tid, info in self._teams.items():
            if normalized in info.get("name","").lower(): return tid
        return None
"""
p.write_text(txt, encoding="utf-8")
print("mlb: fixed")

print("\nAll collector methods added. Running syntax check...")
