"""In-game rule-break detection from ER:LC kill and join logs (no Discord code, so it is unit-tested).

What the ER:LC API tells us: who killed whom and when, who joined/left and when, each player's team and wanted
stars. From that we can spot:
  * rdm         — one player killing many people in a short time (mass RDM)
  * spawn_kill  — killing someone seconds after they joined
  * team_kill   — law enforcement killing law enforcement, or Fire / DOT / EMS killing anyone
  * nlr         — a player killing the person who killed them within the New Life Rule time
  * combat_log  — leaving the server while wanted, or right after a kill
The API does NOT say how someone died (gun or car), so VDM can't be told apart from RDM automatically: vehicle kills
show up as RDM / team-kill alerts.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional

LEO = {"police", "sheriff", "law enforcement", "state police", "highway patrol"}
NON_COMBAT = {"fire", "ems", "dot", "fire department", "medical"}


def team_kind(team: Optional[str]) -> str:
    t = (team or "").strip().lower()
    if t in LEO or "police" in t or "sheriff" in t or "trooper" in t:
        return "leo"
    if t in NON_COMBAT or "fire" in t or t.startswith("dot") or "ems" in t:
        return "noncombat"
    if t in {"jail", "prison"}:
        return "jail"
    return "civ"


@dataclass
class Alert:
    kind: str
    player: str
    roblox_id: Optional[int]
    details: str
    victims: list[str] = field(default_factory=list)


@dataclass
class Detector:
    rdm_kills: int = 3              # kills ...
    rdm_window: float = 120.0       # ... within this many seconds
    spawn_seconds: float = 20.0
    nlr_seconds: float = 600.0
    combat_log_seconds: float = 45.0
    cooldown: float = 180.0         # same alert for the same player at most every 3 minutes

    kills: deque = field(default_factory=lambda: deque(maxlen=400))     # (ts, killer, killer_id, victim, victim_id)
    joins: dict = field(default_factory=dict)                            # name -> joined ts
    deaths: dict = field(default_factory=dict)                           # victim -> (ts, killer)
    last_alert: dict = field(default_factory=dict)                       # (kind, player) -> ts

    def _ok(self, kind: str, player: str, ts: float) -> bool:
        key = (kind, player.lower())
        if ts - self.last_alert.get(key, -1e18) < self.cooldown:
            return False
        self.last_alert[key] = ts
        return True

    def join(self, name: str, ts: float) -> None:
        self.joins[name.lower()] = ts

    def kill(self, ts: float, killer: str, killer_id: Optional[int], victim: str, victim_id: Optional[int],
             teams: dict[str, str]) -> list[Alert]:
        """teams: lowercase player name -> team name (from the latest player list)."""
        out: list[Alert] = []
        if not killer or not victim or killer.lower() == victim.lower():
            return out
        self.kills.append((ts, killer, killer_id, victim, victim_id))
        k_team, v_team = teams.get(killer.lower()), teams.get(victim.lower())
        # mass RDM
        recent = [k for k in self.kills if k[1].lower() == killer.lower() and ts - k[0] <= self.rdm_window]
        if len(recent) >= self.rdm_kills and self._ok("rdm", killer, ts):
            names = list(dict.fromkeys(k[3] for k in recent))
            out.append(Alert("rdm", killer, killer_id, f"{len(recent)} kills in {int(self.rdm_window // 60) or 1} min"
                             + (f" (team: {k_team})" if k_team else ""), names))
        # spawn kill
        joined = self.joins.get(victim.lower())
        if joined is not None and 0 <= ts - joined <= self.spawn_seconds and self._ok("spawn_kill", killer, ts):
            out.append(Alert("spawn_kill", killer, killer_id, f"killed {victim} {int(ts - joined)}s after they joined", [victim]))
        # team kill
        kk, vk = team_kind(k_team), team_kind(v_team)
        if k_team and ((kk == "leo" and vk == "leo") or kk == "noncombat") and self._ok("team_kill", killer, ts):
            what = "law enforcement killed law enforcement" if kk == "leo" else f"{k_team} (non-combat team) killed someone"
            out.append(Alert("team_kill", killer, killer_id, f"{what}: {killer} ({k_team}) killed {victim} ({v_team or '?'})", [victim]))
        # NLR / revenge kill: the killer was killed by this victim a short while ago
        prev = self.deaths.get(killer.lower())
        if prev and prev[1].lower() == victim.lower() and ts - prev[0] <= self.nlr_seconds and self._ok("nlr", killer, ts):
            out.append(Alert("nlr", killer, killer_id, f"revenge kill: {victim} killed {killer} {int((ts - prev[0]) // 60)} min "
                                                         f"earlier (NLR is {int(self.nlr_seconds // 60)} min)", [victim]))
        self.deaths[victim.lower()] = (ts, killer)
        return out

    def leave(self, ts: float, name: str, roblox_id: Optional[int], wanted_stars: int = 0) -> list[Alert]:
        out: list[Alert] = []
        self.joins.pop(name.lower(), None)
        if wanted_stars and wanted_stars > 0 and self._ok("combat_log", name, ts):
            out.append(Alert("combat_log", name, roblox_id, f"left the server with {wanted_stars} wanted star(s)"))
            return out
        last_kill = max((k[0] for k in self.kills if k[1].lower() == name.lower()), default=None)
        if last_kill is not None and 0 <= ts - last_kill <= self.combat_log_seconds and self._ok("combat_log", name, ts):
            out.append(Alert("combat_log", name, roblox_id, f"left {int(ts - last_kill)}s after killing someone"))
        return out
