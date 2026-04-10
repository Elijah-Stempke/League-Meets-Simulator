// ===========================
// STATE
// ===========================
const state = {
  gender: "M",
  leagues: [],
  expandedLeagues: {},
  expandedTeams: {},
  view: null,      // {type: "standings"|"dual_meet"|"finals", ...}
  currentAthletes: [],
  currentAthleteIds: [],
  meetTotals: {},
  projectionToggle: true,
};

const EVENTS_BOYS = [
  "4x100m Relay","1600m","110m Hurdles","400m","100m",
  "800m","300m Hurdles","200m","3200m","4x400m Relay"
];
const EVENTS_GIRLS = [
  "4x100m Relay","1600m","100m Hurdles","400m","100m",
  "800m","300m Hurdles","200m","3200m","4x400m Relay"
];
const DUAL_PTS  = {1:5, 2:3, 3:1};
const FINALS_PTS = {1:8, 2:6, 3:4, 4:2, 5:1};

function getEvents() {
  return state.gender === "M" ? EVENTS_BOYS : EVENTS_GIRLS;
}

// ===========================
// API HELPERS
// ===========================
async function api(method, path, body) {
  const opts = { method, headers: {"Content-Type":"application/json"} };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(path, opts);
  return r.json();
}

// ===========================
// TOAST
// ===========================
function showToast(msg, type="") {
  let t = document.querySelector(".toast");
  if (!t) {
    t = document.createElement("div");
    t.className = "toast";
    document.body.appendChild(t);
  }
  t.className = `toast ${type}`;
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove("show"), 3000);
}

// ===========================
// POLL SCRAPE STATUS
// ===========================
function pollScrapeStatus(jobKey, onDone) {
  const interval = setInterval(async () => {
    const s = await api("GET", `/api/scrape/status/${jobKey}`);
    showToast(s.message);
    if (!s.running) {
      clearInterval(interval);
      if (s.message === "Done") {
        showToast("Sync complete!", "success");
        onDone();
      } else {
        showToast(s.message, "error");
      }
    }
  }, 2000);
}

// ===========================
// SIDEBAR RENDERING
// ===========================
async function loadLeagues() {
  state.leagues = await api("GET", "/api/leagues");
  renderSidebar();
}

function renderSidebar() {
  const el = document.getElementById("sidebarScroll");
  if (!state.leagues.length) {
    el.innerHTML = `<div style="padding:16px;font-size:12px;color:#bbb;text-align:center;">No leagues yet.<br>Click + to create one.</div>`;
    return;
  }
  el.innerHTML = "";
  for (const league of state.leagues) {
    el.appendChild(renderLeagueSection(league));
  }
}

function renderLeagueSection(league) {
  const div = document.createElement("div");
  div.className = "league-section";

  const isExpanded = state.expandedLeagues[league.id];
  const isActive = state.view?.league_id === league.id && state.view?.type === "standings";

  const nameRow = document.createElement("div");
  nameRow.className = `league-name-row ${isActive ? "active" : ""}`;
  nameRow.innerHTML = `
    <span class="league-chevron ${isExpanded ? "open" : ""}">›</span>
    <span>${league.name}</span>
  `;
  nameRow.onclick = () => {
    state.expandedLeagues[league.id] = !state.expandedLeagues[league.id];
    openStandings(league);
  };
  div.appendChild(nameRow);

  if (isExpanded && league._teams) {
    for (const team of league._teams) {
      div.appendChild(renderTeamBlock(league, team));
    }
    // Finals row
    const finalsRow = document.createElement("div");
    const isFActive = state.view?.type === "finals" && state.view?.league_id === league.id;
    finalsRow.className = `finals-row ${isFActive ? "active" : ""}`;
    finalsRow.innerHTML = `🏆 League Finals`;
    finalsRow.onclick = () => openFinals(league);
    div.appendChild(finalsRow);
  }

  if (isExpanded && !league._teams) {
    loadTeamsForLeague(league);
  }

  return div;
}

async function loadTeamsForLeague(league) {
  const [teams, meets] = await Promise.all([
    api("GET", `/api/leagues/${league.id}/teams`),
    api("GET", `/api/leagues/${league.id}/dual-meets`)
  ]);
  league._teams = teams;
  league._meets = meets;
  renderSidebar();
}

function renderTeamBlock(league, team) {
  const div = document.createElement("div");
  div.className = "team-block";

  const isExpanded = state.expandedTeams[team.id];
  const teamRow = document.createElement("div");
  teamRow.className = "team-row";
  teamRow.innerHTML = `
    <span class="team-chevron">${isExpanded ? "▾" : "▸"}</span>
    <span>${team.name}</span>
    <button class="team-sync-btn" title="Sync all events for this team">↻ Sync</button>
  `;
  teamRow.querySelector("span:nth-child(1)").onclick = () => {
    state.expandedTeams[team.id] = !state.expandedTeams[team.id];
    renderSidebar();
  };
  teamRow.querySelector("span:nth-child(2)").onclick = () => {
    state.expandedTeams[team.id] = !state.expandedTeams[team.id];
    renderSidebar();
  };
  teamRow.querySelector(".team-sync-btn").onclick = async (e) => {
    e.stopPropagation();
    showToast(`Syncing ${team.name}...`);
    const res = await api("POST", "/api/scrape/team", {
      team_id: team.id,
      athletic_net_id: team.athletic_net_id,
      gender: state.gender
    });
    pollScrapeStatus(res.job_key, () => {
      if (state.view?.type === "dual_meet" || state.view?.type === "finals") {
        openEvent(state.view.currentEvent);
      }
    });
  };
  div.appendChild(teamRow);

  if (isExpanded) {
    const meetsList = document.createElement("div");
    meetsList.className = "meets-list";
    const teamMeets = (league._meets || []).filter(
      m => m.team1_id === team.id || m.team2_id === team.id
    );
    for (const meet of teamMeets) {
      const opponent = meet.team1_id === team.id
        ? league._teams.find(t => t.id === meet.team2_id)
        : league._teams.find(t => t.id === meet.team1_id);
      const isDone = !!meet.actual_winner_id;
      const isActive = state.view?.type === "dual_meet" && state.view?.meet_id === meet.id;
      const item = document.createElement("div");
      item.className = `meet-item ${isDone ? "done" : ""} ${isActive ? "active" : ""}`;
      item.innerHTML = `
        <div class="meet-dot ${isDone ? "done" : ""} ${isActive ? "active" : ""}"></div>
        vs ${opponent?.name || "Unknown"}
      `;
      item.onclick = () => openDualMeet(league, meet, team, opponent);
      meetsList.appendChild(item);
    }
    div.appendChild(meetsList);
  }

  return div;
}

// ===========================
// OPEN VIEWS
// ===========================
async function openStandings(league) {
  state.view = { type: "standings", league_id: league.id, league_name: league.name };
  renderStandings(league);
}

async function openDualMeet(league, meet, team, opponent) {
  state.view = {
    type: "dual_meet",
    league_id: league.id,
    meet_id: meet.id,
    team1: league._teams.find(t => t.id === meet.team1_id),
    team2: league._teams.find(t => t.id === meet.team2_id),
    meet,
    currentEvent: getEvents()[0],
  };
  renderMeetShell();
  loadEventData();
}

async function openFinals(league) {
  const finalsData = await api("GET", `/api/leagues/${league.id}/finals`);
  state.view = {
    type: "finals",
    league_id: league.id,
    league,
    finals_id: finalsData.id,
    currentEvent: getEvents()[0],
  };
  renderFinalsShell();
  loadEventData();
}

// ===========================
// STANDINGS VIEW
// ===========================
async function renderStandings(league) {
  const panel = document.getElementById("mainPanel");
  panel.innerHTML = `
    <div class="standings-area">
      <div class="standings-topbar">
        <span class="standings-topbar-title">${league.name} — Standings · ${state.gender === "M" ? "Boys" : "Girls"}</span>
        <div class="toggle-wrap">
          Include projections
          <label class="toggle">
            <input type="checkbox" id="projToggle" ${state.projectionToggle ? "checked" : ""}>
            <div class="toggle-track"></div>
            <div class="toggle-thumb"></div>
          </label>
        </div>
      </div>
      <div id="standingsTableWrap"></div>
      <div class="standings-legend">
        <span><span class="legend-dot" style="background:#1a1a18;"></span>Confirmed</span>
        <span><span class="legend-dot" style="background:var(--color-blue);"></span>Projected from simulation</span>
      </div>
    </div>
  `;

  document.getElementById("projToggle").onchange = async (e) => {
    state.projectionToggle = e.target.checked;
    await fetchAndRenderStandingsTable(league.id);
  };

  await fetchAndRenderStandingsTable(league.id);
}

async function fetchAndRenderStandingsTable(leagueId) {
  const data = await api("GET", `/api/leagues/${leagueId}/standings?projections=${state.projectionToggle}&gender=${state.gender}`);
  const wrap = document.getElementById("standingsTableWrap");
  if (!wrap) return;

  let rows = "";
  data.forEach((s, i) => {
    const winsConf = s.wins_confirmed;
    const lossesConf = s.losses_confirmed;
    const winsProj = s.wins_projected;
    const lossesProj = s.losses_projected;

    const recordHtml = state.projectionToggle
      ? `<span class="wins">${winsConf + winsProj}W</span><span class="losses"> – ${lossesConf + lossesProj}L</span>
         ${winsProj ? `<span class="pts-projected">(${winsConf}W confirmed)</span>` : ""}`
      : `<span class="wins">${winsConf}W</span><span class="losses"> – ${lossesConf}L</span>`;

    const dualPts = s.dual_pts_confirmed;
    const dualProj = s.dual_pts_projected;
    const finalsPts = s.finals_pts_confirmed;
    const finalsProj = s.finals_pts_projected;
    const total = s.total_projected;

    rows += `<tr>
      <td><span class="rank-cell">${i + 1}</span></td>
      <td class="team-name-cell">${s.team_name}</td>
      <td class="center record-cell">${recordHtml}</td>
      <td class="center">
        <span class="pts-confirmed">${dualPts}</span>
        ${state.projectionToggle && dualProj ? `<span class="pts-projected">+${dualProj} proj.</span>` : ""}
      </td>
      <td class="center">
        ${finalsPts ? `<span class="pts-confirmed">${finalsPts}</span>` :
          (state.projectionToggle && finalsProj ? `<span class="pts-projected">${finalsProj} proj.</span>` : `<span class="pts-dash">—</span>`)}
      </td>
      <td class="center">
        <span class="${state.projectionToggle && (dualProj || finalsProj) ? "total-projected" : "total-confirmed"}">${total}</span>
      </td>
    </tr>`;
  });

  wrap.innerHTML = `
    <table class="standings-table">
      <thead>
        <tr>
          <th style="width:32px;">#</th>
          <th>Team</th>
          <th class="center">Record</th>
          <th class="center">Dual meet pts</th>
          <th class="center">Finals pts</th>
          <th class="center">Total</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}

// ===========================
// DUAL MEET SHELL
// ===========================
function renderMeetShell() {
  const { team1, team2, meet } = state.view;
  const panel = document.getElementById("mainPanel");
  const hasWinner = !!meet.actual_winner_id;
  const winnerName = hasWinner
    ? (meet.actual_winner_id === team1.id ? team1.name : team2.name)
    : null;

  panel.innerHTML = `
    <div class="topbar">
      <div class="topbar-left">
        <div class="topbar-title">${team1.name} vs ${team2.name}</div>
        <div class="topbar-sub">Dual Meet · ${state.gender === "M" ? "Boys" : "Girls"}</div>
      </div>
      <div class="scoreboard-dual">
        <div class="score-team">
          <div class="score-name">${team1.name.split(" ")[0]}</div>
          <div class="score-pts" id="score1">0</div>
        </div>
        <div class="score-divider">–</div>
        <div class="score-team">
          <div class="score-name">${team2.name.split(" ")[0]}</div>
          <div class="score-pts" id="score2">0</div>
        </div>
      </div>
      <button class="winner-btn ${hasWinner ? "winner-set" : ""}" id="winnerBtn">
        ${hasWinner ? `✓ ${winnerName} won` : "Mark actual winner ›"}
      </button>
    </div>
    <div class="content-area">
      <div class="event-sidebar" id="eventSidebar"></div>
      <div class="race-panel" id="racePanel">
        <div class="no-athletes">Select an event</div>
      </div>
    </div>
  `;

  renderEventSidebar();
  document.getElementById("winnerBtn").onclick = () => openWinnerModal();
  refreshTotals();
}

// ===========================
// FINALS SHELL
// ===========================
function renderFinalsShell() {
  const { league } = state.view;
  const teams = league._teams || [];
  const panel = document.getElementById("mainPanel");

  const scoreRows = teams.map(t =>
    `<tr><td>${t.name}</td><td id="fscore_${t.id}">0</td></tr>`
  ).join("");

  panel.innerHTML = `
    <div class="topbar">
      <div class="topbar-left">
        <div class="topbar-title">League Finals</div>
        <div class="topbar-sub">${league.name} · ${state.gender === "M" ? "Boys" : "Girls"}</div>
      </div>
      <div class="scoreboard-finals">
        <table class="score-table" id="finalsScoreTable">
          ${scoreRows}
        </table>
      </div>
    </div>
    <div class="content-area">
      <div class="event-sidebar" id="eventSidebar"></div>
      <div class="race-panel" id="racePanel">
        <div class="no-athletes">Select an event</div>
      </div>
    </div>
  `;

  renderEventSidebar();
  refreshTotals();
}

// ===========================
// EVENT SIDEBAR
// ===========================
function renderEventSidebar() {
  const sidebar = document.getElementById("eventSidebar");
  if (!sidebar) return;
  sidebar.innerHTML = "";
  for (const event of getEvents()) {
    const item = document.createElement("div");
    item.className = `event-item ${state.view.currentEvent === event ? "active" : ""}`;
    item.textContent = event;
    item.onclick = () => {
      state.view.currentEvent = event;
      renderEventSidebar();
      loadEventData();
    };
    sidebar.appendChild(item);
  }
}

// ===========================
// LOAD EVENT DATA
// ===========================
async function loadEventData() {
  const panel = document.getElementById("racePanel");
  if (!panel) return;
  panel.innerHTML = `<div class="no-athletes">Loading...</div>`;

  const event = state.view.currentEvent;
  let data;

  if (state.view.type === "dual_meet") {
    data = await api("GET",
      `/api/dual-meets/${state.view.meet_id}/event-order?event=${encodeURIComponent(event)}&gender=${state.gender}`
    );
  } else {
    data = await api("GET",
      `/api/finals/${state.view.finals_id}/event-order?event=${encodeURIComponent(event)}&gender=${state.gender}`
    );
  }

  state.currentAthletes = data.athletes || [];
  state.currentAthleteIds = data.athlete_ids || [];
  renderRacePanel();
}

// ===========================
// RACE PANEL RENDERING
// ===========================
function renderRacePanel() {
  const panel = document.getElementById("racePanel");
  if (!panel) return;
  const event = state.view.currentEvent;
  const isFinals = state.view.type === "finals";
  const pointsMap = isFinals ? FINALS_PTS : DUAL_PTS;

  panel.innerHTML = `
    <div class="race-header">
      <div>
        <div class="race-title">${event}</div>
        <div class="race-sub">Drag to reorder · ${isFinals ? "Top 5 score" : "Top 3 score"}</div>
      </div>
      <button class="sync-event-btn" id="syncEventBtn">↻ Sync ${event}</button>
    </div>
    <div id="athleteList"></div>
  `;

  document.getElementById("syncEventBtn").onclick = () => syncCurrentEvent();
  renderAthleteCards();
}

function renderAthleteCards() {
  const list = document.getElementById("athleteList");
  if (!list) return;
  const isFinals = state.view.type === "finals";
  const pointsMap = isFinals ? FINALS_PTS : DUAL_PTS;

  if (!state.currentAthletes.length) {
    list.innerHTML = `<div class="no-athletes">No athlete data yet — use Sync to fetch PRs.</div>`;
    return;
  }

  list.innerHTML = "";
  state.currentAthletes.forEach((athlete, i) => {
    const place = i + 1;
    const pts = pointsMap[place] || 0;

    const badgeClass = place <= 5 ? `place-${place}` : "place-n";
    const ptsHtml = pts > 0
      ? `<div class="pts-badge">+${pts} pt${pts !== 1 ? "s" : ""}</div>`
      : `<div class="pts-none">—</div>`;
    const teamChip = isFinals ? `<div class="team-chip">${athlete.team_name?.split(" ")[0] || ""}</div>` : "";
    const metaText = isFinals
      ? `Gr. ${athlete.grade || "—"}`
      : `${athlete.team_name || ""} · Gr. ${athlete.grade || "—"}`;

    if (i > 0) {
      const hint = document.createElement("div");
      hint.className = "drag-hint";
      hint.textContent = "· · ·";
      list.appendChild(hint);
    }

    const card = document.createElement("div");
    card.className = "athlete-card";
    card.draggable = true;
    card.dataset.index = i;
    card.dataset.athleteId = athlete.id;
    card.innerHTML = `
      <div class="place-badge ${badgeClass}">${place}</div>
      <div class="athlete-info">
        <div class="athlete-name">${athlete.athlete_name}</div>
        <div class="athlete-meta">${metaText}</div>
      </div>
      ${teamChip}
      <div class="pr-badge">${athlete.pr_time || "—"}</div>
      ${ptsHtml}
    `;

    // Drag events
    card.addEventListener("dragstart", onDragStart);
    card.addEventListener("dragover", onDragOver);
    card.addEventListener("dragleave", onDragLeave);
    card.addEventListener("drop", onDrop);
    card.addEventListener("dragend", onDragEnd);

    list.appendChild(card);
  });
}

// ===========================
// DRAG AND DROP
// ===========================
let dragSrcIndex = null;

function onDragStart(e) {
  dragSrcIndex = parseInt(this.dataset.index);
  this.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
}

function onDragOver(e) {
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  document.querySelectorAll(".athlete-card").forEach(c => c.classList.remove("drag-over"));
  this.classList.add("drag-over");
}

function onDragLeave() {
  this.classList.remove("drag-over");
}

function onDrop(e) {
  e.preventDefault();
  const dropIndex = parseInt(this.dataset.index);
  if (dragSrcIndex === null || dragSrcIndex === dropIndex) return;

  // Reorder arrays
  const athletes = [...state.currentAthletes];
  const ids = [...state.currentAthleteIds];
  const [movedAthlete] = athletes.splice(dragSrcIndex, 1);
  const [movedId] = ids.splice(dragSrcIndex, 1);
  athletes.splice(dropIndex, 0, movedAthlete);
  ids.splice(dropIndex, 0, movedId);

  state.currentAthletes = athletes;
  state.currentAthleteIds = ids;

  renderAthleteCards();
  saveEventOrder();
}

function onDragEnd() {
  document.querySelectorAll(".athlete-card").forEach(c => {
    c.classList.remove("dragging");
    c.classList.remove("drag-over");
  });
  dragSrcIndex = null;
}

// ===========================
// SAVE ORDER + REFRESH SCORES
// ===========================
async function saveEventOrder() {
  const event = state.view.currentEvent;
  let res;

  if (state.view.type === "dual_meet") {
    res = await api("POST", `/api/dual-meets/${state.view.meet_id}/event-order`, {
      event,
      gender: state.gender,
      athlete_ids: state.currentAthleteIds
    });
  } else {
    res = await api("POST", `/api/finals/${state.view.finals_id}/event-order`, {
      event,
      gender: state.gender,
      athlete_ids: state.currentAthleteIds
    });
  }

  if (res.totals) {
    updateScoreboard(res.totals);
  }
}

async function refreshTotals() {
  let totals;
  if (state.view.type === "dual_meet") {
    totals = await api("GET", `/api/dual-meets/${state.view.meet_id}/totals?gender=${state.gender}`);
  } else if (state.view.type === "finals") {
    totals = await api("GET", `/api/finals/${state.view.finals_id}/totals?gender=${state.gender}`);
  }
  if (totals) updateScoreboard(totals);
}

function updateScoreboard(totals) {
  if (state.view.type === "dual_meet") {
    const t1 = state.view.team1;
    const t2 = state.view.team2;
    const s1 = document.getElementById("score1");
    const s2 = document.getElementById("score2");
    if (s1) s1.textContent = totals[t1.id] || 0;
    if (s2) s2.textContent = totals[t2.id] || 0;
  } else if (state.view.type === "finals") {
    const teams = state.view.league._teams || [];
    // Sort by score to highlight leader
    let maxPts = -1;
    let leaderId = null;
    for (const [tid, pts] of Object.entries(totals)) {
      if (pts > maxPts) { maxPts = pts; leaderId = parseInt(tid); }
    }
    teams.forEach(t => {
      const el = document.getElementById(`fscore_${t.id}`);
      if (el) {
        el.textContent = totals[t.id] || 0;
        el.closest("tr").className = t.id === leaderId ? "leader" : "";
      }
    });
  }
}

// ===========================
// SYNC EVENT
// ===========================
async function syncCurrentEvent() {
  const btn = document.getElementById("syncEventBtn");
  if (btn) { btn.textContent = "Syncing..."; btn.classList.add("syncing"); }

  const event = state.view.currentEvent;
  const meetType = state.view.type === "dual_meet" ? "dual" : "finals";
  const meetId = state.view.type === "dual_meet" ? state.view.meet_id : state.view.finals_id;

  const res = await api("POST", "/api/scrape/event", {
    meet_type: meetType,
    meet_id: meetId,
    event_name: event,
    gender: state.gender
  });

  pollScrapeStatus(res.job_key, async () => {
    if (btn) { btn.textContent = `↻ Sync ${event}`; btn.classList.remove("syncing"); }
    await loadEventData();
    await refreshTotals();
  });
}

// ===========================
// MARK ACTUAL WINNER MODAL
// ===========================
function openWinnerModal() {
  const { team1, team2, meet } = state.view;
  const modal = document.getElementById("winnerModal");
  const body = document.getElementById("winnerModalBody");

  body.innerHTML = `
    <button class="winner-option ${meet.actual_winner_id === team1.id ? "selected" : ""}"
      data-id="${team1.id}">${team1.name}</button>
    <button class="winner-option ${meet.actual_winner_id === team2.id ? "selected" : ""}"
      data-id="${team2.id}">${team2.name}</button>
    <button class="clear-winner-btn">Clear winner (use projection)</button>
  `;

  body.querySelectorAll(".winner-option").forEach(btn => {
    btn.onclick = async () => {
      const winnerId = parseInt(btn.dataset.id);
      await api("POST", `/api/dual-meets/${meet.id}/winner`, { winner_id: winnerId });
      meet.actual_winner_id = winnerId;
      // Update league meets cache
      const league = state.leagues.find(l => l.id === state.view.league_id);
      if (league?._meets) {
        const m = league._meets.find(m => m.id === meet.id);
        if (m) m.actual_winner_id = winnerId;
      }
      modal.style.display = "none";
      renderMeetShell();
      loadEventData();
    };
  });

  body.querySelector(".clear-winner-btn").onclick = async () => {
    await api("POST", `/api/dual-meets/${meet.id}/winner`, { winner_id: null });
    meet.actual_winner_id = null;
    const league = state.leagues.find(l => l.id === state.view.league_id);
    if (league?._meets) {
      const m = league._meets.find(m => m.id === meet.id);
      if (m) m.actual_winner_id = null;
    }
    modal.style.display = "none";
    renderMeetShell();
    loadEventData();
  };

  document.getElementById("winnerModalClose").onclick = () => modal.style.display = "none";
  modal.style.display = "flex";
}

// ===========================
// CREATE LEAGUE WIZARD
// ===========================
let wizardStep = 1;
let wizardData = { name: "", teams: [] };
let verifyTimers = {};
let verifiedTeams = {};

function openWizard() {
  wizardStep = 1;
  wizardData = { name: "", teams: Array(5).fill(null).map(() => ({ id: "", name: "", valid: false })) };
  verifiedTeams = {};
  renderWizard();
  document.getElementById("wizardModal").style.display = "flex";
}

function renderWizard() {
  const body = document.getElementById("wizardBody");
  body.innerHTML = "";

  // Step 1
  const step1 = makeStep(1, "Name your league", "Give your league an identifying name", wizardStep >= 1);
  if (wizardStep >= 1) {
    const bodyEl = step1.querySelector(".step-body");
    bodyEl.innerHTML = `
      <div class="field-label">League name</div>
      <input type="text" id="leagueName" placeholder="e.g. Pacific League" value="${wizardData.name}">
    `;
    if (wizardStep === 1) {
      const btn = document.createElement("button");
      btn.className = "step-btn";
      btn.textContent = "Continue →";
      btn.onclick = () => {
        const val = document.getElementById("leagueName").value.trim();
        if (!val) { showToast("Enter a league name", "error"); return; }
        wizardData.name = val;
        wizardStep = 2;
        renderWizard();
      };
      bodyEl.appendChild(btn);
    }
  }
  body.appendChild(step1);

  // Step 2
  const step2 = makeStep(2, "Add your 5 teams", "Enter each team's Athletic.net ID — found in the team URL", wizardStep >= 2);
  if (wizardStep >= 2) {
    const bodyEl = step2.querySelector(".step-body");
    let inputsHtml = `<div class="team-inputs">`;
    for (let i = 0; i < 5; i++) {
      const t = wizardData.teams[i];
      inputsHtml += `
        <div class="team-input-row">
          <div class="team-num">${i + 1}</div>
          <div class="team-input-wrap">
            <input type="text" class="team-id-input" data-idx="${i}"
              placeholder="Enter team ID..." value="${t.id || ""}">
            <span class="verify-badge ${t.valid ? "verified" : (t.id && !t.valid ? "error" : "checking")}" id="vbadge_${i}">
              ${t.valid ? t.name : (t.id && !t.valid ? "Not found" : "Not verified")}
            </span>
          </div>
        </div>`;
    }
    inputsHtml += `</div><div class="verify-hint">All 5 teams must be verified to continue.</div>`;

    const continueBtn = `<button class="step-btn" id="step2Btn" ${allVerified() ? "" : "disabled"}>Continue →</button>`;
    bodyEl.innerHTML = inputsHtml + continueBtn;

    bodyEl.querySelectorAll(".team-id-input").forEach(input => {
      input.oninput = (e) => {
        const idx = parseInt(e.target.dataset.idx);
        const val = e.target.value.trim();
        wizardData.teams[idx].id = val;
        wizardData.teams[idx].valid = false;
        wizardData.teams[idx].name = "";
        document.getElementById(`vbadge_${idx}`).className = "verify-badge checking";
        document.getElementById(`vbadge_${idx}`).textContent = "Checking...";

        clearTimeout(verifyTimers[idx]);
        if (val.length > 2) {
          verifyTimers[idx] = setTimeout(() => verifyTeamInput(idx, val), 800);
        } else {
          document.getElementById(`vbadge_${idx}`).textContent = "Not verified";
        }
      };
    });

    document.getElementById("step2Btn").onclick = () => {
      wizardStep = 3;
      renderWizard();
    };
  }
  body.appendChild(step2);

  // Step 3
  const step3 = makeStep(3, "Confirm and create", "Review your league before creating it", wizardStep >= 3);
  if (wizardStep >= 3) {
    const bodyEl = step3.querySelector(".step-body");
    const teamRows = wizardData.teams.map(t =>
      `<div class="confirm-team-row">
        <span class="confirm-check">✓</span> ${t.name}
        <span class="confirm-team-id">ID ${t.id}</span>
      </div>`
    ).join("");

    bodyEl.innerHTML = `
      <div class="field-label">League name</div>
      <div class="confirm-league-name">${wizardData.name}</div>
      <div class="field-label">Teams</div>
      <div class="confirm-teams">${teamRows}</div>
      <div class="confirm-note">Creating this league will automatically generate all 10 dual meet matchups and a league finals slot.</div>
      <div class="btn-row">
        <button class="step-btn" id="backBtn">← Back</button>
        <button class="step-btn primary" id="createBtn">Create league</button>
      </div>
    `;

    bodyEl.querySelector("#backBtn").onclick = () => { wizardStep = 2; renderWizard(); };
    bodyEl.querySelector("#createBtn").onclick = createLeague;
  }
  body.appendChild(step3);
}

function makeStep(num, title, sub, active) {
  const div = document.createElement("div");
  div.className = `wizard-step ${!active ? "locked" : ""}`;
  const statusClass = wizardStep > num ? "done" : (wizardStep === num ? "active" : "upcoming");
  div.innerHTML = `
    <div class="step-header">
      <div class="step-num ${statusClass}">${wizardStep > num ? "✓" : num}</div>
      <div>
        <div class="step-title">${title}</div>
        <div class="step-sub">${sub}</div>
      </div>
    </div>
    <div class="step-body"></div>
  `;
  return div;
}

async function verifyTeamInput(idx, athleticNetId) {
  const badge = document.getElementById(`vbadge_${idx}`);
  if (!badge) return;
  badge.className = "verify-badge checking";
  badge.textContent = "Checking...";

  try {
    const res = await api("GET", `/api/verify-team/${athleticNetId}`);
    if (res.valid) {
      wizardData.teams[idx].valid = true;
      wizardData.teams[idx].name = res.name;
      badge.className = "verify-badge verified";
      badge.textContent = res.name;
    } else {
      wizardData.teams[idx].valid = false;
      badge.className = "verify-badge error";
      badge.textContent = "Not found";
    }
  } catch {
    badge.className = "verify-badge error";
    badge.textContent = "Error";
  }

  const btn = document.getElementById("step2Btn");
  if (btn) btn.disabled = !allVerified();
}

function allVerified() {
  return wizardData.teams.every(t => t.valid);
}

async function createLeague() {
  const btn = document.querySelector("#createBtn");
  if (btn) { btn.disabled = true; btn.textContent = "Creating..."; }

  const res = await api("POST", "/api/leagues", {
    name: wizardData.name,
    teams: wizardData.teams.map(t => ({ name: t.name, athletic_net_id: t.id }))
  });

  if (res.id) {
    document.getElementById("wizardModal").style.display = "none";
    showToast(`${wizardData.name} created!`, "success");
    await loadLeagues();
  } else {
    showToast("Error creating league", "error");
    if (btn) { btn.disabled = false; btn.textContent = "Create league"; }
  }
}

// ===========================
// GENDER TOGGLE
// ===========================
document.querySelectorAll(".gender-btn").forEach(btn => {
  btn.onclick = () => {
    state.gender = btn.dataset.gender;
    document.querySelectorAll(".gender-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");

    // Re-render current view with new gender
    if (state.view?.type === "standings") {
      const league = state.leagues.find(l => l.id === state.view.league_id);
      if (league) renderStandings(league);
    } else if (state.view?.type === "dual_meet") {
      renderMeetShell();
      loadEventData();
    } else if (state.view?.type === "finals") {
      renderFinalsShell();
      loadEventData();
    }
  };
});

// ===========================
// WIZARD OPEN/CLOSE
// ===========================
document.getElementById("newLeagueBtn").onclick = openWizard;
document.getElementById("wizardClose").onclick = () => {
  document.getElementById("wizardModal").style.display = "none";
};
document.getElementById("wizardModal").onclick = (e) => {
  if (e.target === e.currentTarget) e.currentTarget.style.display = "none";
};
document.getElementById("winnerModal").onclick = (e) => {
  if (e.target === e.currentTarget) e.currentTarget.style.display = "none";
};

// ===========================
// INIT
// ===========================
loadLeagues();
