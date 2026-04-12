// ===========================
// STATE
// ===========================
const state = {
  gender: "M",
  leagues: [],
  expandedLeagues: {},
  expandedTeams: {},
  view: null,
  currentAthletes: [],
  currentAthleteIds: [],
  projectionToggle: true,
};

const EVENTS_BOYS  = ["4x100m Relay","1600m","110m Hurdles","400m","100m","800m","300m Hurdles","200m","3200m","4x400m Relay","Shot Put","Discus","High Jump","Long Jump","Triple Jump"];
const EVENTS_GIRLS = ["4x100m Relay","1600m","100m Hurdles","400m","100m","800m","300m Hurdles","200m","3200m","4x400m Relay","Shot Put","Discus","High Jump","Long Jump","Triple Jump"];
const RELAY_EVENTS = ["4x100m Relay", "4x400m Relay"];
const DUAL_PTS   = {1:5, 2:3, 3:1};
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
function showToast(msg, type) {
  let t = document.querySelector(".toast");
  if (!t) {
    t = document.createElement("div");
    t.className = "toast";
    document.body.appendChild(t);
  }
  t.className = "toast" + (type ? " " + type : "");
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
    const s = await api("GET", "/api/scrape/status/" + jobKey);
    showToast(s.message);
    if (!s.running) {
      clearInterval(interval);
      if (s.message === "Done") { showToast("Sync complete!", "success"); onDone(); }
      else { showToast(s.message, "error"); }
    }
  }, 2000);
}

// ===========================
// SIDEBAR
// ===========================
async function loadLeagues() {
  state.leagues = await api("GET", "/api/leagues");
  renderSidebar();
}

function renderSidebar() {
  const el = document.getElementById("sidebarScroll");
  if (!state.leagues.length) {
    el.innerHTML = '<div style="padding:16px;font-size:12px;color:#bbb;text-align:center;">No leagues yet.<br>Click + to create one.</div>';
    return;
  }
  el.innerHTML = "";
  state.leagues.forEach(league => el.appendChild(renderLeagueSection(league)));
}

function renderLeagueSection(league) {
  const div = document.createElement("div");
  div.className = "league-section";
  const isExpanded = state.expandedLeagues[league.id];
  const isActive = state.view && state.view.league_id === league.id && state.view.type === "standings";

  const nameRow = document.createElement("div");
  nameRow.className = "league-name-row" + (isActive ? " active" : "");
  const chevron = document.createElement("span");
  chevron.className = "league-chevron" + (isExpanded ? " open" : "");
  chevron.textContent = "›";
  const nameSpan = document.createElement("span");
  nameSpan.textContent = league.name;
  nameSpan.style.flex = "1";
  const deleteBtn = document.createElement("button");
  deleteBtn.className = "league-delete-btn";
  deleteBtn.title = "Delete league";
  deleteBtn.textContent = "✕";
  deleteBtn.onclick = e => { e.stopPropagation(); confirmDeleteLeague(league); };
  nameRow.appendChild(chevron);
  nameRow.appendChild(nameSpan);
  nameRow.appendChild(deleteBtn);
  nameRow.onclick = () => {
    state.expandedLeagues[league.id] = !state.expandedLeagues[league.id];
    if (state.expandedLeagues[league.id]) openStandings(league);
    else renderSidebar();
  };
  div.appendChild(nameRow);

  if (isExpanded && league._teams) {
    league._teams.forEach(team => div.appendChild(renderTeamBlock(league, team)));
    const finalsRow = document.createElement("div");
    const isFActive = state.view && state.view.type === "finals" && state.view.league_id === league.id;
    finalsRow.className = "finals-row" + (isFActive ? " active" : "");
    finalsRow.textContent = "🏆 League Finals";
    finalsRow.onclick = () => openFinals(league);
    div.appendChild(finalsRow);
  }

  if (isExpanded && !league._teams) loadTeamsForLeague(league);
  return div;
}

async function loadTeamsForLeague(league) {
  const [teams, meets] = await Promise.all([
    api("GET", "/api/leagues/" + league.id + "/teams"),
    api("GET", "/api/leagues/" + league.id + "/dual-meets")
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
  teamRow.innerHTML =
    '<span class="team-chevron">' + (isExpanded ? "▾" : "▸") + '</span>' +
    '<span class="team-name-text">' + team.name + '</span>' +
    '<button class="team-sync-btn">↻ Sync</button>';

  const toggleExpand = () => { state.expandedTeams[team.id] = !state.expandedTeams[team.id]; renderSidebar(); };
  teamRow.querySelector(".team-chevron").onclick = e => { e.stopPropagation(); toggleExpand(); };
  teamRow.querySelector(".team-name-text").onclick = toggleExpand;
  teamRow.querySelector(".team-sync-btn").onclick = async e => {
    e.stopPropagation();
    showToast("Syncing " + team.name + "...");
    const res = await api("POST", "/api/scrape/team", { team_id: team.id, athletic_net_id: team.athletic_net_id, gender: state.gender });
    pollScrapeStatus(res.job_key, () => { if (state.view && state.view.type !== "standings") loadEventData(); });
  };
  div.appendChild(teamRow);

  if (isExpanded) {
    const meetsList = document.createElement("div");
    meetsList.className = "meets-list";
    (league._meets || [])
      .filter(m => m.team1_id === team.id || m.team2_id === team.id)
      .forEach(meet => {
        const opp = league._teams.find(t => t.id === (meet.team1_id === team.id ? meet.team2_id : meet.team1_id));
        const isDone = !!meet.actual_winner_id;
        const isActive = state.view && state.view.type === "dual_meet" && state.view.meet_id === meet.id;
        const item = document.createElement("div");
        item.className = "meet-item" + (isDone ? " done" : "") + (isActive ? " active" : "");
        item.innerHTML = '<div class="meet-dot' + (isDone ? " done" : "") + '"></div>vs ' + (opp ? opp.name : "Unknown");
        item.onclick = () => openDualMeet(league, meet, team, opp);
        meetsList.appendChild(item);
      });
    div.appendChild(meetsList);
  }
  return div;
}

// ===========================
// VIEWS
// ===========================
async function openStandings(league) {
  state.view = { type: "standings", league_id: league.id };
  renderSidebar();
  renderStandings(league);
}

async function openDualMeet(league, meet, team, opponent) {
  state.view = {
    type: "dual_meet", league_id: league.id, meet_id: meet.id,
    team1: league._teams.find(t => t.id === meet.team1_id),
    team2: league._teams.find(t => t.id === meet.team2_id),
    meet, currentEvent: getEvents()[0],
  };
  renderSidebar();
  renderMeetShell();
  loadEventData();
}

async function openFinals(league) {
  const finalsData = await api("GET", "/api/leagues/" + league.id + "/finals");
  state.view = { type: "finals", league_id: league.id, league, finals_id: finalsData.id, currentEvent: getEvents()[0] };
  renderSidebar();
  renderFinalsShell();
  loadEventData();
}

// ===========================
// STANDINGS
// ===========================
async function renderStandings(league) {
  const panel = document.getElementById("mainPanel");
  panel.innerHTML =
    '<div class="standings-area">' +
      '<div class="standings-topbar">' +
        '<span class="standings-topbar-title">' + league.name + ' — Standings · ' + (state.gender === "M" ? "Boys" : "Girls") + '</span>' +
        '<div class="toggle-wrap">Include projections' +
          '<label class="toggle"><input type="checkbox" id="projToggle"' + (state.projectionToggle ? " checked" : "") + '>' +
          '<div class="toggle-track"></div><div class="toggle-thumb"></div></label>' +
        '</div>' +
      '</div>' +
      '<div id="standingsTableWrap"></div>' +
      '<div class="standings-legend">' +
        '<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#1a1a18;margin-right:4px;"></span>Confirmed</span>' +
        '<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--color-blue);margin-right:4px;"></span>Projected</span>' +
      '</div>' +
    '</div>';
  document.getElementById("projToggle").onchange = async e => {
    state.projectionToggle = e.target.checked;
    await fetchAndRenderStandingsTable(league.id);
  };
  await fetchAndRenderStandingsTable(league.id);
}

async function fetchAndRenderStandingsTable(leagueId) {
  const data = await api("GET", "/api/leagues/" + leagueId + "/standings?projections=" + state.projectionToggle + "&gender=" + state.gender);
  const wrap = document.getElementById("standingsTableWrap");
  if (!wrap) return;
  let rows = "";
  data.forEach((s, i) => {
    const wT = s.wins_confirmed + (state.projectionToggle ? s.wins_projected : 0);
    const lT = s.losses_confirmed + (state.projectionToggle ? s.losses_projected : 0);
    const isProj = state.projectionToggle && (s.dual_pts_projected || s.finals_pts_projected);
    rows +=
      '<tr>' +
        '<td><span class="rank-cell">' + (i+1) + '</span></td>' +
        '<td class="team-name-cell">' + s.team_name + '</td>' +
        '<td class="center"><span class="wins">' + wT + 'W</span><span class="losses"> – ' + lT + 'L</span></td>' +
        '<td class="center"><span class="pts-confirmed">' + s.dual_pts_confirmed + '</span>' +
          (state.projectionToggle && s.dual_pts_projected ? '<span class="pts-projected">+' + s.dual_pts_projected + ' proj.</span>' : '') +
        '</td>' +
        '<td class="center">' +
          (s.finals_pts_confirmed ? '<span class="pts-confirmed">' + s.finals_pts_confirmed + '</span>' :
           (state.projectionToggle && s.finals_pts_projected ? '<span class="pts-projected">' + s.finals_pts_projected + ' proj.</span>' : '<span class="pts-dash">—</span>')) +
        '</td>' +
        '<td class="center"><span class="' + (isProj ? "total-projected" : "total-confirmed") + '">' + s.total_projected + '</span></td>' +
      '</tr>';
  });
  wrap.innerHTML =
    '<table class="standings-table"><thead><tr>' +
      '<th style="width:32px;">#</th><th>Team</th><th class="center">Record</th>' +
      '<th class="center">Dual meet pts</th><th class="center">Finals pts</th><th class="center">Total</th>' +
    '</tr></thead><tbody>' + rows + '</tbody></table>';
}

// ===========================
// DUAL MEET SHELL
// ===========================
function renderMeetShell() {
  const { team1, team2, meet } = state.view;
  const hasWinner = !!meet.actual_winner_id;
  const winnerName = hasWinner ? (meet.actual_winner_id === team1.id ? team1.name : team2.name) : null;
  document.getElementById("mainPanel").innerHTML =
    '<div class="topbar">' +
      '<div class="topbar-left">' +
        '<div class="topbar-title">' + team1.name + ' vs ' + team2.name + '</div>' +
        '<div class="topbar-sub">Dual Meet · ' + (state.gender === "M" ? "Boys" : "Girls") + '</div>' +
      '</div>' +
      '<div class="scoreboard-dual">' +
        '<div class="score-team"><div class="score-name">' + team1.name + '</div><div class="score-pts" id="score1">0</div></div>' +
        '<div class="score-divider">–</div>' +
        '<div class="score-team"><div class="score-name">' + team2.name + '</div><div class="score-pts" id="score2">0</div></div>' +
      '</div>' +
      '<button class="winner-btn' + (hasWinner ? " winner-set" : "") + '" id="winnerBtn">' + (hasWinner ? "✓ " + winnerName + " won" : "Mark actual winner ›") + '</button>' +
    '</div>' +
    '<div class="content-area">' +
      '<div class="event-sidebar" id="eventSidebar"></div>' +
      '<div class="race-panel" id="racePanel"><div class="no-athletes">Select an event</div></div>' +
    '</div>';
  renderEventSidebar();
  document.getElementById("winnerBtn").onclick = openWinnerModal;
  refreshTotals();
}

// ===========================
// FINALS SHELL
// ===========================
function renderFinalsShell() {
  const teams = state.view.league._teams || [];
  const scoreRows = teams.map(t => '<tr><td>' + t.name + '</td><td id="fscore_' + t.id + '">0</td></tr>').join("");
  document.getElementById("mainPanel").innerHTML =
    '<div class="topbar">' +
      '<div class="topbar-left">' +
        '<div class="topbar-title">League Finals</div>' +
        '<div class="topbar-sub">' + state.view.league.name + ' · ' + (state.gender === "M" ? "Boys" : "Girls") + '</div>' +
      '</div>' +
      '<div class="scoreboard-finals"><table class="score-table"><tbody>' + scoreRows + '</tbody></table></div>' +
    '</div>' +
    '<div class="content-area">' +
      '<div class="event-sidebar" id="eventSidebar"></div>' +
      '<div class="race-panel" id="racePanel"><div class="no-athletes">Select an event</div></div>' +
    '</div>';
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
  getEvents().forEach(event => {
    const item = document.createElement("div");
    item.className = "event-item" + (state.view.currentEvent === event ? " active" : "");
    item.textContent = event;
    item.onclick = () => { state.view.currentEvent = event; renderEventSidebar(); loadEventData(); };
    sidebar.appendChild(item);
  });
}

// ===========================
// LOAD EVENT DATA
// ===========================
async function loadEventData() {
  const panel = document.getElementById("racePanel");
  if (!panel) return;
  panel.innerHTML = '<div class="no-athletes">Loading...</div>';
  const event = encodeURIComponent(state.view.currentEvent);
  const url = state.view.type === "dual_meet"
    ? "/api/dual-meets/" + state.view.meet_id + "/event-order?event=" + event + "&gender=" + state.gender
    : "/api/finals/" + state.view.finals_id + "/event-order?event=" + event + "&gender=" + state.gender;
  const data = await api("GET", url);
  state.currentAthletes   = data.athletes   || [];
  state.currentAthleteIds = data.athlete_ids || [];
  renderRacePanel();
  refreshTotals();
}

// ===========================
// RACE PANEL
// ===========================
function renderRacePanel() {
  const panel = document.getElementById("racePanel");
  if (!panel) return;
  const event = state.view.currentEvent;
  const isFinals = state.view.type === "finals";
  panel.innerHTML =
    '<div class="race-header">' +
      '<div><div class="race-title">' + event + '</div>' +
      '<div class="race-sub">Drag to reorder · ' + (isFinals ? "Top 5 score" : "Top 3 score") + '</div></div>' +
      '<button class="sync-event-btn" id="syncEventBtn">↻ Sync ' + event + '</button>' +
    '</div>' +
    '<div id="athleteList"></div>';
  document.getElementById("syncEventBtn").onclick = syncCurrentEvent;
  renderAthleteCards();
}

function renderAthleteCards() {
  const list = document.getElementById("athleteList");
  if (!list) return;
  const isFinals  = state.view.type === "finals";
  const event     = state.view.currentEvent;
  const isRelay   = RELAY_EVENTS.includes(event);
  
  let pointsMap;
  if (isRelay) {
    pointsMap = isFinals ? {1:8, 2:6, 3:4, 4:2} : {1:5};
  } else {
    pointsMap = isFinals ? FINALS_PTS : DUAL_PTS;
  }

  if (!state.currentAthletes.length) {
    list.innerHTML = '<div class="no-athletes">No athlete data yet — use Sync to fetch PRs.</div>';
    return;
  }
  list.innerHTML = "";
  state.currentAthletes.forEach((athlete, i) => {
    const place = i + 1;
    const pts   = pointsMap[place] || 0;
    const badgeClass = place <= 5 ? "place-" + place : "place-n";
    const ptsHtml = pts > 0 ? '<div class="pts-badge">+' + pts + ' pt' + (pts !== 1 ? "s" : "") + '</div>' : '<div class="pts-none">—</div>';
    const teamChip = isFinals ? '<div class="team-chip">' + (athlete.team_name || "") + '</div>' : "";
    const metaText = isFinals ? "Gr. " + (athlete.grade || "—") : (athlete.team_name || "") + " · Gr. " + (athlete.grade || "—");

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
    card.innerHTML =
      '<div class="place-badge ' + badgeClass + '">' + place + '</div>' +
      '<div class="athlete-info"><div class="athlete-name">' + athlete.athlete_name + '</div>' +
      '<div class="athlete-meta">' + metaText + '</div></div>' +
      teamChip +
      '<div class="pr-badge">' + (athlete.pr_time || "—") + '</div>' + ptsHtml;

    card.addEventListener("dragstart", onDragStart);
    card.addEventListener("dragover",  onDragOver);
    card.addEventListener("dragleave", onDragLeave);
    card.addEventListener("drop",      onDrop);
    card.addEventListener("dragend",   onDragEnd);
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
  return false;
}

function onDragLeave() {
  this.classList.remove("drag-over");
}

function onDrop(e) {
  e.preventDefault();
  e.stopPropagation();
  const dropIndex = parseInt(this.dataset.index);
  if (dragSrcIndex === null || isNaN(dropIndex) || dragSrcIndex === dropIndex) return false;
  const athletes = state.currentAthletes.slice();
  const ids      = state.currentAthleteIds.slice();
  athletes.splice(dropIndex, 0, athletes.splice(dragSrcIndex, 1)[0]);
  ids.splice(dropIndex, 0, ids.splice(dragSrcIndex, 1)[0]);
  state.currentAthletes   = athletes;
  state.currentAthleteIds = ids;
  renderAthleteCards();
  saveEventOrder();
  return false;
}

function onDragEnd() {
  document.querySelectorAll(".athlete-card").forEach(c => { c.classList.remove("dragging"); c.classList.remove("drag-over"); });
  dragSrcIndex = null;
}

// ===========================
// SAVE ORDER + SCORES
// ===========================
async function saveEventOrder() {
  const event = state.view.currentEvent;
  const body  = { event, gender: state.gender, athlete_ids: state.currentAthleteIds };
  const url   = state.view.type === "dual_meet"
    ? "/api/dual-meets/" + state.view.meet_id + "/event-order"
    : "/api/finals/" + state.view.finals_id + "/event-order";
  const res = await api("POST", url, body);
  if (res && res.totals) updateScoreboard(res.totals);
}

async function refreshTotals() {
  const url = state.view.type === "dual_meet"
    ? "/api/dual-meets/" + state.view.meet_id + "/totals?gender=" + state.gender
    : "/api/finals/" + state.view.finals_id + "/totals?gender=" + state.gender;
  const totals = await api("GET", url);
  if (totals) updateScoreboard(totals);
}

function updateScoreboard(totals) {
  if (state.view.type === "dual_meet") {
    const s1 = document.getElementById("score1");
    const s2 = document.getElementById("score2");
    if (s1) s1.textContent = totals[state.view.team1.id] || 0;
    if (s2) s2.textContent = totals[state.view.team2.id] || 0;
  } else if (state.view.type === "finals") {
    const teams = state.view.league._teams || [];
    const tbody = document.querySelector(".scoreboard-finals .score-table tbody");
    if (!tbody) return;

    // Create a ranked list and sort by points descending
    const ranked = teams
      .map(t => ({ ...t, pts: totals[t.id] || 0 }))
      .sort((a, b) => b.pts - a.pts);

    tbody.innerHTML = ranked.map((t, i) => {
      const isLeader = i === 0 && t.pts > 0;
      return `<tr class="${isLeader ? 'leader' : ''}">
        <td>${t.name}</td>
        <td id="fscore_${t.id}">${t.pts}</td>
      </tr>`;
    }).join("");
  }
}

// ===========================
// SYNC EVENT
// ===========================
async function syncCurrentEvent() {
  const btn   = document.getElementById("syncEventBtn");
  const event = state.view.currentEvent;
  if (btn) { btn.textContent = "Syncing..."; btn.classList.add("syncing"); }
  const res = await api("POST", "/api/scrape/event", {
    meet_type: state.view.type === "dual_meet" ? "dual" : "finals",
    meet_id:   state.view.type === "dual_meet" ? state.view.meet_id : state.view.finals_id,
    event_name: event, gender: state.gender
  });
  pollScrapeStatus(res.job_key, async () => {
    if (btn) { btn.textContent = "↻ Sync " + event; btn.classList.remove("syncing"); }
    await loadEventData();
    await refreshTotals();
  });
}

// ===========================
// WINNER MODAL
// ===========================
function openWinnerModal() {
  const { team1, team2, meet } = state.view;
  const modal = document.getElementById("winnerModal");
  const body  = document.getElementById("winnerModalBody");
  body.innerHTML =
    '<button class="winner-option' + (meet.actual_winner_id === team1.id ? " selected" : "") + '" data-id="' + team1.id + '">' + team1.name + '</button>' +
    '<button class="winner-option' + (meet.actual_winner_id === team2.id ? " selected" : "") + '" data-id="' + team2.id + '">' + team2.name + '</button>' +
    '<button class="clear-winner-btn">Clear winner (use projection)</button>';

  body.querySelectorAll(".winner-option").forEach(btn => {
    btn.onclick = async () => {
      const winnerId = parseInt(btn.dataset.id);
      await api("POST", "/api/dual-meets/" + meet.id + "/winner", { winner_id: winnerId });
      meet.actual_winner_id = winnerId;
      const league = state.leagues.find(l => l.id === state.view.league_id);
      if (league && league._meets) { const m = league._meets.find(m => m.id === meet.id); if (m) m.actual_winner_id = winnerId; }
      modal.style.display = "none";
      renderSidebar(); renderMeetShell(); loadEventData();
    };
  });
  body.querySelector(".clear-winner-btn").onclick = async () => {
    await api("POST", "/api/dual-meets/" + meet.id + "/winner", { winner_id: null });
    meet.actual_winner_id = null;
    const league = state.leagues.find(l => l.id === state.view.league_id);
    if (league && league._meets) { const m = league._meets.find(m => m.id === meet.id); if (m) m.actual_winner_id = null; }
    modal.style.display = "none";
    renderSidebar(); renderMeetShell(); loadEventData();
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

function resetWizard() {
  wizardStep = 1;
  wizardData = { name: "", teams: [{id:""},{id:""},{id:""},{id:""},{id:""}] };
}

function openWizard() {
  resetWizard();
  renderWizard();
  document.getElementById("wizardModal").style.display = "flex";
}

function renderWizard() {
  const body = document.getElementById("wizardBody");
  body.innerHTML = "";

  // Progress bar
  const bar = document.createElement("div");
  bar.style.cssText = "display:flex;gap:8px;align-items:center;margin-bottom:20px;";
  for (let n = 1; n <= 3; n++) {
    const dot = document.createElement("div");
    const done = n < wizardStep, active = n === wizardStep;
    dot.style.cssText = "width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:500;flex-shrink:0;" +
      "background:" + (done ? "var(--color-success-light)" : active ? "var(--color-blue-light)" : "#f0efea") + ";" +
      "color:" + (done ? "var(--color-success)" : active ? "var(--color-blue-text)" : "#bbb") + ";";
    dot.textContent = done ? "✓" : n;
    bar.appendChild(dot);
    if (n < 3) {
      const line = document.createElement("div");
      line.style.cssText = "flex:1;height:1px;background:" + (n < wizardStep ? "var(--color-success)" : "#e8e7e2") + ";";
      bar.appendChild(line);
    }
  }
  body.appendChild(bar);

  if (wizardStep === 1) renderStep1(body);
  else if (wizardStep === 2) renderStep2(body);
  else if (wizardStep === 3) renderStep3(body);
}

function renderStep1(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:12px;";
  h.textContent = "Name your league";
  body.appendChild(h);

  const lbl = document.createElement("div");
  lbl.className = "field-label";
  lbl.textContent = "League name";
  body.appendChild(lbl);

  const inp = document.createElement("input");
  inp.type = "text";
  inp.id = "leagueName";
  inp.placeholder = "e.g. Pacific League";
  inp.value = wizardData.name;
  body.appendChild(inp);

  const btn = document.createElement("button");
  btn.className = "step-btn";
  btn.style.marginTop = "14px";
  btn.textContent = "Continue →";
  btn.onclick = () => {
    const val = document.getElementById("leagueName").value.trim();
    if (!val) { showToast("Enter a league name", "error"); return; }
    wizardData.name = val;
    wizardStep = 2;
    renderWizard();
  };
  body.appendChild(btn);
}

function renderStep2(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:4px;";
  h.textContent = "Add your 5 teams";
  body.appendChild(h);

  const sub = document.createElement("div");
  sub.className = "field-label";
  sub.style.marginBottom = "10px";
  sub.textContent = "Enter each team's Athletic.net ID — found in the URL: athletic.net/team/[ID]/track-and-field";
  body.appendChild(sub);

  const container = document.createElement("div");
  container.className = "team-inputs";
  body.appendChild(container);

  for (let i = 0; i < 5; i++) {
    const t = wizardData.teams[i];
    const row = document.createElement("div");
    row.className = "team-input-row";
    const num = document.createElement("div");
    num.className = "team-num";
    num.textContent = i + 1;
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "team-id-input";
    inp.placeholder = "Enter team ID...";
    inp.value = t.id || "";
    inp.oninput = (idx => e => {
      wizardData.teams[idx].id = e.target.value.trim();
      const btn = document.getElementById("step2Btn");
      if (btn) btn.disabled = !allFilled();
    })(i);
    row.appendChild(num);
    row.appendChild(inp);
    container.appendChild(row);
  }

  const hint = document.createElement("div");
  hint.className = "verify-hint";
  hint.style.marginBottom = "12px";
  hint.textContent = "All 5 IDs are required. Team names will be fetched automatically after creation.";
  body.appendChild(hint);

  const btn = document.createElement("button");
  btn.className = "step-btn";
  btn.id = "step2Btn";
  btn.textContent = "Continue →";
  btn.disabled = !allFilled();
  btn.onclick = () => { wizardStep = 3; renderWizard(); };
  body.appendChild(btn);
}

function renderStep3(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:12px;";
  h.textContent = "Confirm and create";
  body.appendChild(h);

  const nl = document.createElement("div"); nl.className = "field-label"; nl.textContent = "League name";
  body.appendChild(nl);
  const nd = document.createElement("div"); nd.className = "confirm-league-name"; nd.textContent = wizardData.name;
  body.appendChild(nd);

  const tl = document.createElement("div"); tl.className = "field-label"; tl.style.marginTop = "12px"; tl.textContent = "Teams";
  body.appendChild(tl);

  const teamsDiv = document.createElement("div");
  teamsDiv.className = "confirm-teams";
  wizardData.teams.forEach(t => {
    const row = document.createElement("div");
    row.className = "confirm-team-row";
    row.innerHTML = '<span class="confirm-check">✓</span> ID ' + t.id + '<span class="confirm-team-id">(name fetched after creation)</span>';
    teamsDiv.appendChild(row);
  });
  body.appendChild(teamsDiv);

  const note = document.createElement("div");
  note.className = "confirm-note";
  note.style.marginTop = "12px";
  note.textContent = "Creating this league will automatically generate all 10 dual meet matchups and a league finals slot.";
  body.appendChild(note);

  const btnRow = document.createElement("div");
  btnRow.className = "btn-row";
  const back = document.createElement("button");
  back.className = "step-btn"; back.textContent = "← Back";
  back.onclick = () => { wizardStep = 2; renderWizard(); };
  const create = document.createElement("button");
  create.className = "step-btn primary"; create.textContent = "Create league";
  create.onclick = createLeague;
  btnRow.appendChild(back); btnRow.appendChild(create);
  body.appendChild(btnRow);
}

function allFilled() {
  return wizardData.teams.every(t => t.id && t.id.length > 0);
}

async function createLeague() {
  const btn = document.querySelector(".step-btn.primary");
  if (btn) { btn.disabled = true; btn.textContent = "Creating..."; }
  const res = await api("POST", "/api/leagues", {
    name: wizardData.name,
    teams: wizardData.teams.map(t => ({ athletic_net_id: t.id }))
  });
  if (res.id) {
    document.getElementById("wizardModal").style.display = "none";
    showToast(wizardData.name + " created!", "success");
    await loadLeagues();
  } else {
    showToast("Error creating league", "error");
    if (btn) { btn.disabled = false; btn.textContent = "Create league"; }
  }
}


// ===========================
// DELETE LEAGUE
// ===========================
function confirmDeleteLeague(league) {
  if (!confirm('Delete "' + league.name + '"? This cannot be undone.')) return;
  api("DELETE", "/api/leagues/" + league.id).then(() => {
    // Clear view if we're looking at this league
    if (state.view && state.view.league_id === league.id) {
      state.view = null;
      document.getElementById("mainPanel").innerHTML =
        '<div class="empty-state"><div class="empty-icon">🏆</div>' +
        '<div class="empty-title">Select a meet or league</div>' +
        '<div class="empty-sub">Choose from the sidebar to get started, or create a new league.</div></div>';
    }
    delete state.expandedLeagues[league.id];
    showToast(league.name + " deleted", "");
    loadLeagues();
  }).catch(() => showToast("Error deleting league", "error"));
}

// ===========================
// GENDER TOGGLE
// ===========================
document.querySelectorAll(".gender-btn").forEach(btn => {
  btn.onclick = () => {
    state.gender = btn.dataset.gender;
    document.querySelectorAll(".gender-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    if (!state.view) return;
    if (state.view.type === "standings") {
      const league = state.leagues.find(l => l.id === state.view.league_id);
      if (league) renderStandings(league);
    } else if (state.view.type === "dual_meet") {
      renderMeetShell(); loadEventData();
    } else if (state.view.type === "finals") {
      renderFinalsShell(); loadEventData();
    }
  };
});

// ===========================
// MODAL CONTROLS
// ===========================
document.getElementById("newLeagueBtn").onclick = openWizard;
document.getElementById("wizardClose").onclick = () => document.getElementById("wizardModal").style.display = "none";
document.getElementById("wizardModal").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.style.display = "none"; };
document.getElementById("winnerModal").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.style.display = "none"; };

// ===========================
// INIT
// ===========================
loadLeagues();