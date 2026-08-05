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
  currentEventConfigured: true,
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
  if (appMode === "leagues") renderSidebar();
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
        const winnerId = state.gender === "M" ? meet.actual_winner_male_id : meet.actual_winner_female_id;
        const isDone = !!winnerId;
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
  setMobileTitle(league.name);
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
  const t1 = league._teams.find(t => t.id === meet.team1_id);
  const t2 = league._teams.find(t => t.id === meet.team2_id);
  setMobileTitle(t1 && t2 ? `${t1.name} vs ${t2.name}` : "Dual Meet");
  closeSidebar();
}

async function openFinals(league) {
  const finalsData = await api("GET", "/api/leagues/" + league.id + "/finals");
  state.view = { type: "finals", league_id: league.id, league, finals_id: finalsData.id, currentEvent: getEvents()[0] };
  renderSidebar();
  renderFinalsShell();
  loadEventData();
  setMobileTitle(`${league.name} Finals`);
  closeSidebar();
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
  const winnerId = state.gender === "M" ? meet.actual_winner_male_id : meet.actual_winner_female_id;
  const hasWinner = !!winnerId;
  const winnerName = hasWinner ? (winnerId === team1.id ? team1.name : team2.name) : null;
  document.getElementById("mainPanel").innerHTML =
    '<div class="topbar">' +
      '<div class="topbar-left">' +
        '<div class="topbar-title">' + team1.name + ' vs ' + team2.name + '</div>' +
        '<div class="topbar-sub">Dual Meet · ' + (state.gender === "M" ? "Boys" : "Girls") + 
          ' <span class="mobile-score-pill" id="mobileScorePill"></span></div>' +
      '</div>' +
      '<div class="scoreboard-dual desktop-only">' +
        '<div class="score-team"><div class="score-name">' + team1.name + '</div><div class="score-pts" id="score1">0</div></div>' +
        '<div class="score-divider">–</div>' +
        '<div class="score-team"><div class="score-name">' + team2.name + '</div><div class="score-pts" id="score2">0</div></div>' +
      '</div>' +
      '<button class="winner-btn' + (hasWinner ? " winner-set" : "") + '" id="winnerBtn">' + (hasWinner ? "✓" : "Winner ›") + '</button>' +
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
function renderFinalsShell() {
  const teams = state.view.league._teams || [];
  const scoreRows = teams.map(t => '<tr><td>' + t.name + '</td><td id="fscore_' + t.id + '">0</td></tr>').join("");
  document.getElementById("mainPanel").innerHTML =
    '<div class="topbar">' +
      '<div class="topbar-left">' +
        '<div class="topbar-title">League Finals</div>' +
        '<div class="topbar-sub">' + state.view.league.name + ' · ' + (state.gender === "M" ? "Boys" : "Girls") + '</div>' +
      '</div>' +
      '<button class="standings-toggle-btn mobile-only" id="mobileStandingsBtn">🏆 Scores</button>' +
      '<div class="scoreboard-finals desktop-only"><table class="score-table"><tbody>' + scoreRows + '</tbody></table></div>' +
    '</div>' +
    '<div class="content-area">' +
      '<div class="event-sidebar" id="eventSidebar"></div>' +
      '<div class="race-panel" id="racePanel"><div class="no-athletes">Select an event</div></div>' +
    '</div>';
  renderEventSidebar();
  document.getElementById("mobileStandingsBtn").onclick = () => {
    const sb = document.querySelector(".scoreboard-finals");
    sb.classList.toggle("mobile-standings-overlay");
  };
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
  state.currentEventConfigured = state.view.type !== "finals" || data.configured === true;

  if (state.view.type === "finals" && !state.currentEventConfigured) {
    renderFinalsConfigurePrompt();
  } else {
    renderRacePanel();
  }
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
  const editBtn = isFinals
    ? '<button class="edit-athletes-btn" id="editAthletesBtn">✎ Edit participants</button>'
    : '';
  panel.innerHTML =
    '<div class="race-header">' +
      '<div><div class="race-title">' + event + '</div>' +
      '<div class="race-sub">Drag to reorder · ' + (isFinals ? "Top 5 score" : "Top 3 score") + '</div></div>' +
      '<div class="race-header-actions">' + editBtn +
        '<button class="sync-event-btn" id="syncEventBtn">↻ Sync ' + event + '</button>' +
      '</div>' +
    '</div>' +
    '<div id="athleteList"></div>';
  if (isFinals) document.getElementById("editAthletesBtn").onclick = openFinalsAthleteSelector;
  document.getElementById("syncEventBtn").onclick = syncCurrentEvent;
  renderAthleteCards();
}

function renderFinalsConfigurePrompt() {
  const panel = document.getElementById("racePanel");
  if (!panel) return;
  const event = state.view.currentEvent;
  panel.innerHTML =
    '<div class="race-header">' +
      '<div><div class="race-title">' + event + '</div>' +
      '<div class="race-sub">No athletes selected yet</div></div>' +
      '<div class="race-header-actions">' +
        '<button class="sync-event-btn" id="syncEventBtn">↻ Sync ' + event + '</button>' +
      '</div>' +
    '</div>' +
    '<div class="configure-prompt">' +
      '<div class="configure-prompt-icon">👥</div>' +
      '<div class="configure-prompt-text">Choose which athletes will compete in this event</div>' +
      '<button class="configure-athletes-btn" id="configureAthletesBtn">Configure Athletes</button>' +
    '</div>';
  document.getElementById("syncEventBtn").onclick = syncCurrentEvent;
  document.getElementById("configureAthletesBtn").onclick = openFinalsAthleteSelector;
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
    const metaText = (athlete.team_name || "") + " · Gr. " + (athlete.grade || "—");

    if (i > 0) {
      const hint = document.createElement("div");
      hint.className = "drag-hint";
      hint.textContent = "· · ·";
      list.appendChild(hint);
    }

    const card = document.createElement("div");
    card.className = "athlete-card" + (athlete.is_injured ? " athlete-card-injured" : "");
    card.draggable = true;
    card.dataset.index = i;
    const displayName = (isRelay && athlete.athlete_name === "Relay Team")
      ? (athlete.team_name || "Relay Team")
      : athlete.athlete_name;
    const injuredBadge = athlete.is_injured ? '<span class="athlete-injured-badge">Injured</span>' : "";
    card.innerHTML =
      '<div class="place-badge ' + badgeClass + '">' + place + '</div>' +
      '<div class="athlete-info"><div class="athlete-name">' + displayName + injuredBadge + '</div>' +
      '<div class="athlete-meta">' + metaText + '</div></div>' +
      (athlete.team_logo_url
        ? '<img class="team-logo desktop-only" src="' + athlete.team_logo_url + '" alt="' + (athlete.team_name || "") + '" onerror="this.style.display=\'none\'">'
        : (isFinals ? '<div class="team-chip desktop-only">' + (athlete.team_name || "") + '</div>' : "")) +
      '<div class="pr-wrap">' +
        '<div class="pr-badge">' + (athlete.pr_time || "—") + '</div>' +
        '<button class="edit-pr-btn" title="Edit time">✎</button>' +
      '</div>' +
      ptsHtml;

    card.querySelector(".edit-pr-btn").addEventListener("click", e => {
      e.stopPropagation();
      startPrEdit(athlete, i, card);
    });
    card.addEventListener("dragstart", onDragStart);
    card.addEventListener("dragover",  onDragOver);
    card.addEventListener("dragleave", onDragLeave);
    card.addEventListener("drop",      onDrop);
    card.addEventListener("dragend",   onDragEnd);
    card.addEventListener("click", () => {
      if (!trackWasDragged) openAthleteDetail({
        id: athlete.id, name: athlete.athlete_name, team: athlete.team_name, grade: athlete.grade,
        pr: athlete.pr_time, athleticNetId: athlete.athletic_net_id,
        isInjured: !!athlete.is_injured, sport: "track",
        onSavePR: async newPR => {
          const res = await api("PATCH", `/api/athletes/${athlete.id}/pr`, { pr_time: newPR });
          if (res.ok) { athlete.pr_time = res.pr_time; athlete.pr_seconds = res.pr_seconds; renderAthleteCards(); }
          return !!res.ok;
        },
        onToggleInjured: async injured => {
          if (!athlete.athletic_net_id) return;
          await api("PATCH", `/api/athlete-metadata/${athlete.athletic_net_id}`, { is_injured: injured ? 1 : 0 });
          athlete.is_injured = injured ? 1 : 0;
          renderAthleteCards();
        },
      });
    });
    list.appendChild(card);
  });
}

function startPrEdit(athlete, index, card) {
  const badge = card.querySelector(".pr-badge");
  const btn   = card.querySelector(".edit-pr-btn");
  const original = athlete.pr_time || "";
  let done = false;

  badge.textContent = "";
  btn.style.display = "none";
  card.draggable = false;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "pr-edit-input";
  input.value = original;
  badge.appendChild(input);
  input.addEventListener("mousedown", e => e.stopPropagation());
  input.focus();
  input.select();

  const finish = (save) => {
    if (done) return;
    done = true;
    card.draggable = true;
    const newVal = input.value.trim();
    if (save && newVal && newVal !== original) {
      api("PATCH", "/api/athletes/" + athlete.id + "/pr", { pr_time: newVal })
        .then(res => {
          if (res.ok) {
            state.currentAthletes[index].pr_time = res.pr_time;
            state.currentAthletes[index].pr_seconds = res.pr_seconds;
            renderAthleteCards();
          } else {
            showToast(res.error || "Invalid format", "error");
            badge.textContent = original || "—";
            btn.style.display = "";
          }
        });
    } else {
      badge.textContent = original || "—";
      btn.style.display = "";
    }
  };

  input.addEventListener("keydown", e => {
    if (e.key === "Enter")  { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

// ===========================
// DRAG AND DROP
// ===========================
let dragSrcIndex = null;
let trackWasDragged = false;

function onDragStart(e) {
  dragSrcIndex = parseInt(this.dataset.index);
  trackWasDragged = true;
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
  setTimeout(() => { trackWasDragged = false; }, 0);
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
    
    const pill = document.getElementById("mobileScorePill");
    if (pill) {
        pill.textContent = `(${totals[state.view.team1.id] || 0} - ${totals[state.view.team2.id] || 0})`;
        pill.style.display = "inline";
    }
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
// FINALS ATHLETE SELECTOR
// ===========================
async function openFinalsAthleteSelector() {
  const event = encodeURIComponent(state.view.currentEvent);
  const res = await api("GET",
    "/api/finals/" + state.view.finals_id + "/available-athletes?event=" + event + "&gender=" + state.gender
  );
  const allAthletes = res.athletes || [];
  const currentSet = state.currentEventConfigured
    ? new Set(state.currentAthleteIds.map(Number))
    : new Set();
  document.getElementById("finalsAthleteModalTitle").textContent = "Configure: " + state.view.currentEvent;
  renderFinalsAthleteSelector(allAthletes, currentSet);
  document.getElementById("finalsAthleteModal").style.display = "flex";
}

function renderFinalsAthleteSelector(allAthletes, selectedSet) {
  const body = document.getElementById("finalsAthleteModalBody");
  if (!allAthletes.length) {
    body.innerHTML = '<div class="no-athletes" style="padding:20px 0;">No athlete data — sync first.</div>';
    return;
  }
  body.innerHTML = "";
  allAthletes.forEach(athlete => {
    const checked = selectedSet.has(Number(athlete.id));
    const row = document.createElement("label");
    row.className = "athlete-select-row" + (checked ? " checked" : "");
    row.innerHTML =
      '<input type="checkbox" class="athlete-checkbox" value="' + athlete.id + '"' + (checked ? " checked" : "") + '>' +
      '<div class="athlete-select-info">' +
        '<div class="athlete-select-name">' + athlete.athlete_name + '</div>' +
        '<div class="athlete-select-meta">' + (athlete.team_name || "") + ' · Gr. ' + (athlete.grade || "—") + '</div>' +
      '</div>' +
      '<div class="athlete-select-pr">' + (athlete.pr_time || "—") + '</div>';
    const cb = row.querySelector("input");
    cb.onchange = () => row.classList.toggle("checked", cb.checked);
    body.appendChild(row);
  });
}

async function confirmFinalsAthletes() {
  const checkboxes = document.querySelectorAll("#finalsAthleteModalBody .athlete-checkbox:checked");
  const selectedIds = Array.from(checkboxes).map(cb => parseInt(cb.value));
  if (!selectedIds.length) { showToast("Select at least one athlete", "error"); return; }
  const body = { event: state.view.currentEvent, gender: state.gender, athlete_ids: selectedIds };
  const res = await api("POST", "/api/finals/" + state.view.finals_id + "/event-order", body);
  document.getElementById("finalsAthleteModal").style.display = "none";
  await loadEventData();
  if (res && res.totals) updateScoreboard(res.totals);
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
  const currentWinnerId = state.gender === "M" ? meet.actual_winner_male_id : meet.actual_winner_female_id;
  body.innerHTML =
    '<button class="winner-option' + (currentWinnerId === team1.id ? " selected" : "") + '" data-id="' + team1.id + '">' + team1.name + '</button>' +
    '<button class="winner-option' + (currentWinnerId === team2.id ? " selected" : "") + '" data-id="' + team2.id + '">' + team2.name + '</button>' +
    '<button class="clear-winner-btn">Clear winner (use projection)</button>';

  body.querySelectorAll(".winner-option").forEach(btn => {
    btn.onclick = async () => {
      const winnerId = parseInt(btn.dataset.id);
      await api("POST", "/api/dual-meets/" + meet.id + "/winner", { winner_id: winnerId, gender: state.gender });
      if (state.gender === "M") meet.actual_winner_male_id = winnerId;
      else meet.actual_winner_female_id = winnerId;
      const league = state.leagues.find(l => l.id === state.view.league_id);
      if (league && league._meets) {
        const m = league._meets.find(m => m.id === meet.id);
        if (m) {
          if (state.gender === "M") m.actual_winner_male_id = winnerId;
          else m.actual_winner_female_id = winnerId;
        }
      }
      modal.style.display = "none";
      renderMeetShell();
      loadEventData();
    };
  });

  body.querySelector(".clear-winner-btn").onclick = async () => {
    await api("POST", "/api/dual-meets/" + meet.id + "/winner", { winner_id: null, gender: state.gender });
    if (state.gender === "M") meet.actual_winner_male_id = null;
    else meet.actual_winner_female_id = null;
    const league = state.leagues.find(l => l.id === state.view.league_id);
    if (league && league._meets) {
      const m = league._meets.find(m => m.id === meet.id);
      if (m) {
        if (state.gender === "M") m.actual_winner_male_id = null;
        else m.actual_winner_female_id = null;
      }
    }
    modal.style.display = "none";
    renderMeetShell();
    loadEventData();
  };
  modal.style.display = "flex";
}

// ===========================
// LEAGUE WIZARD
// ===========================
let wizardStep = 1;
let wizardData = { name: "", teams: [{id:""},{id:""},{id:""},{id:""},{id:""}] };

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
document.getElementById("newLeagueBtn").onclick = () => {
  if (appMode === "xc-sim") openXCWizard();
  else openWizard();
};
document.getElementById("wizardClose").onclick = () => document.getElementById("wizardModal").style.display = "none";
document.getElementById("wizardModal").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.style.display = "none"; };
document.getElementById("winnerModal").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.style.display = "none"; };
document.getElementById("finalsAthleteModalClose").onclick = () => document.getElementById("finalsAthleteModal").style.display = "none";
document.getElementById("finalsAthleteModal").onclick = e => { if (e.target === e.currentTarget) e.currentTarget.style.display = "none"; };
document.getElementById("finalsAthleteConfirmBtn").onclick = confirmFinalsAthletes;
document.getElementById("finalsAthleteSelectAllBtn").onclick = () => {
  document.querySelectorAll("#finalsAthleteModalBody .athlete-checkbox").forEach(cb => {
    cb.checked = true;
    cb.closest(".athlete-select-row").classList.add("checked");
  });
};

// ===========================
// MOBILE SIDEBAR
// ===========================
function openSidebar() {
  document.querySelector(".sidebar").classList.add("open");
  document.getElementById("sidebarOverlay").classList.add("visible");
  document.body.classList.add("sidebar-open");
}

function closeSidebar() {
  document.querySelector(".sidebar").classList.remove("open");
  document.getElementById("sidebarOverlay").classList.remove("visible");
  document.body.classList.remove("sidebar-open");
}

function setMobileTitle(title) {
  const el = document.getElementById("mobileTopbarTitle");
  if (el) el.textContent = title;
}

document.getElementById("hamburgerBtn").onclick = () => {
  const isOpen = document.querySelector(".sidebar").classList.contains("open");
  isOpen ? closeSidebar() : openSidebar();
};

document.getElementById("sidebarOverlay").onclick = closeSidebar;

// ===========================
// APP SWITCHER
// ===========================
let appMode = "leagues";

const appSwitcherBtn  = document.getElementById("appSwitcherBtn");
const appSwitcherMenu = document.getElementById("appSwitcherMenu");

appSwitcherBtn.onclick = e => {
  e.stopPropagation();
  const isOpen = appSwitcherMenu.classList.toggle("open");
  appSwitcherBtn.classList.toggle("open", isOpen);
  if (isOpen) {
    // Position using fixed coords so sidebar overflow:hidden doesn't clip it
    const r = appSwitcherBtn.getBoundingClientRect();
    appSwitcherMenu.style.top  = (r.bottom + 4) + "px";
    appSwitcherMenu.style.left = r.left + "px";
  }
};
document.addEventListener("click", () => {
  appSwitcherMenu.classList.remove("open");
  appSwitcherBtn.classList.remove("open");
});

appSwitcherMenu.querySelectorAll(".app-switcher-item").forEach(item => {
  item.onclick = e => {
    e.stopPropagation();
    const mode = item.dataset.mode;
    if (mode === appMode) { appSwitcherMenu.classList.remove("open"); appSwitcherBtn.classList.remove("open"); return; }
    appMode = mode;
    const labels = {"leagues": "My Leagues", "meet-scraper": "Meet Scraper", "college-scraper": "College Scraper", "xc-scraper": "Clovis Conversions", "xc-sim": "XC Meet Simulator", "credentials": "Credentials"};
    document.getElementById("appSwitcherLabel").textContent = labels[mode] || mode;
    appSwitcherMenu.querySelectorAll(".app-switcher-item").forEach(i => i.classList.remove("active"));
    item.classList.add("active");
    appSwitcherMenu.classList.remove("open");
    appSwitcherBtn.classList.remove("open");

    const showSidebar = mode === "leagues" || mode === "xc-sim";
    document.getElementById("newLeagueBtn").style.display   = showSidebar ? "" : "none";
    document.querySelector(".gender-toggle").style.display  = mode === "leagues" ? "" : "none";
    document.getElementById("sidebarScroll").style.display  = showSidebar ? "" : "none";

    if (mode === "meet-scraper") {
      setMobileTitle("Meet Scraper");
      closeSidebar();
      renderMeetScraperView();
    } else if (mode === "college-scraper") {
      setMobileTitle("College Scraper");
      closeSidebar();
      renderCollegeScraperView();
    } else if (mode === "xc-scraper") {
      setMobileTitle("Clovis Conversions");
      closeSidebar();
      renderXCScraperView();
    } else if (mode === "xc-sim") {
      setMobileTitle("XC Meet Simulator");
      loadXCConferences();
      if (!xcsim.conferenceId) {
        document.getElementById("mainPanel").innerHTML =
          '<div class="empty-state"><div class="empty-icon">🏃</div>' +
          '<div class="empty-title">Select a conference</div>' +
          '<div class="empty-sub">Choose from the sidebar or click + to create one.</div></div>';
      } else {
        renderXCConferenceView();
      }
    } else if (mode === "credentials") {
      setMobileTitle("Credentials");
      closeSidebar();
      renderCredsView();
    } else {
      setMobileTitle("My Leagues");
      renderSidebar();
      if (!state.view) {
        document.getElementById("mainPanel").innerHTML =
          '<div class="empty-state"><div class="empty-icon">🏆</div>' +
          '<div class="empty-title">Select a meet or league</div>' +
          '<div class="empty-sub">Choose from the sidebar to get started, or create a new league.</div></div>';
      } else if (state.view.type === "standings") {
        const lg = state.leagues.find(l => l.id === state.view.league_id);
        if (lg) renderStandings(lg);
      } else if (state.view.type === "dual_meet") {
        renderMeetShell(); loadEventData();
      } else if (state.view.type === "finals") {
        renderFinalsShell(); loadEventData();
      }
    }
  };
});

// ===========================
// MEET SCRAPER
// ===========================
const ms = {
  selectedEvents: new Set(),
  allEvents: [],
  jobKey: null,
  pollTimer: null,
  lastMeetId: "",
};

async function renderMeetScraperView() {
  const main = document.getElementById("mainPanel");

  if (!ms.allEvents.length) {
    try {
      const res = await fetch("/api/meet-scraper/events");
      ms.allEvents = await res.json();
    } catch (_) {
      main.innerHTML = '<div class="empty-state"><div class="empty-title">Failed to load events.</div></div>';
      return;
    }
  }

  main.innerHTML = "";
  const panel = document.createElement("div");
  panel.className = "ms-panel";
  panel.innerHTML = `
    <div class="ms-title">Meet Scraper</div>
    <div class="ms-desc">Enter an Athletic.net meet ID, pick a gender and select which events to include.
      The scraper will pull every athlete's season-best (or lifetime PR if their mark isn't a PB) and
      give you a CSV ready to import into a spreadsheet.</div>

    <div class="ms-form-row">
      <div class="ms-field">
        <div class="ms-label">Meet ID</div>
        <input class="ms-input" id="msId" type="text" placeholder="e.g. 622028" value="${ms.lastMeetId}">
      </div>
      <div class="ms-field">
        <div class="ms-label">Gender</div>
        <select class="ms-select" id="msGender">
          <option value="M">Boys</option>
          <option value="F">Girls</option>
        </select>
      </div>
    </div>

    <div class="ms-section-label">Events to scrape</div>
    <div class="ms-chips" id="msChips"></div>
    <div class="ms-chip-links">
      <span class="ms-chip-link" id="msSelectAll">Select all</span>
      <span class="ms-chip-link-sep">·</span>
      <span class="ms-chip-link" id="msClearAll">Clear all</span>
    </div>

    <div class="ms-actions">
      <button class="ms-run-btn" id="msRunBtn">Run Scraper</button>
    </div>

    <div id="msProgress" style="display:none;">
      <div class="ms-progress-track"><div class="ms-progress-fill" id="msProgressFill"></div></div>
      <div class="ms-progress-msg" id="msProgressMsg"></div>
    </div>

    <div id="msDownload" style="display:none;">
      <button class="ms-download-btn" id="msDownloadBtn">⬇ Download CSV</button>
    </div>
  `;
  main.appendChild(panel);

  // Build chips
  const chipsEl = document.getElementById("msChips");
  ms.allEvents.forEach(ev => {
    const chip = document.createElement("button");
    chip.className = "ms-chip" + (ms.selectedEvents.has(ev) ? " ms-chip-on" : "");
    chip.textContent = ev;
    chip.onclick = () => {
      const on = chip.classList.toggle("ms-chip-on");
      on ? ms.selectedEvents.add(ev) : ms.selectedEvents.delete(ev);
    };
    chipsEl.appendChild(chip);
  });

  document.getElementById("msSelectAll").onclick = () =>
    chipsEl.querySelectorAll(".ms-chip").forEach(c => { c.classList.add("ms-chip-on"); ms.selectedEvents.add(c.textContent); });
  document.getElementById("msClearAll").onclick = () =>
    chipsEl.querySelectorAll(".ms-chip").forEach(c => { c.classList.remove("ms-chip-on"); ms.selectedEvents.clear(); });

  document.getElementById("msRunBtn").onclick = startMeetScrape;
  document.getElementById("msDownloadBtn").onclick = () => {
    if (ms.jobKey) window.location.href = "/api/meet-scraper/download/" + ms.jobKey;
  };

  // Restore progress if a job is already active
  if (ms.jobKey) { document.getElementById("msProgress").style.display = ""; msRestoreStatus(); }
}

async function startMeetScrape() {
  const meetId = document.getElementById("msId").value.trim();
  const gender  = document.getElementById("msGender").value;
  if (!meetId)                    { showToast("Enter a meet ID", "error"); return; }
  if (!ms.selectedEvents.size)    { showToast("Select at least one event", "error"); return; }

  ms.lastMeetId = meetId;
  clearInterval(ms.pollTimer);
  msSetProgress(0, "Starting...");
  document.getElementById("msProgress").style.display = "";
  document.getElementById("msDownload").style.display = "none";
  document.getElementById("msRunBtn").disabled = true;

  const res = await api("POST", "/api/meet-scraper/run", {
    meet_id: meetId, gender, events: Array.from(ms.selectedEvents)
  });
  if (res.error) { showToast(res.error, "error"); document.getElementById("msRunBtn").disabled = false; return; }
  ms.jobKey = res.job_key;
  msPoll();
}

function msPoll() {
  ms.pollTimer = setInterval(async () => {
    const s = await api("GET", "/api/meet-scraper/status/" + ms.jobKey);
    msSetProgress(s.progress || 0, s.message || "");
    if (!s.running) {
      clearInterval(ms.pollTimer);
      const btn = document.getElementById("msRunBtn");
      if (btn) btn.disabled = false;
      if (s.ready) {
        msSetProgress(100, "✅ Done — your CSV is ready.");
        const dl = document.getElementById("msDownload");
        if (dl) dl.style.display = "";
      } else if (s.error) {
        msSetProgress(s.progress || 0, "❌ " + s.error);
      }
    }
  }, 2000);
}

async function msRestoreStatus() {
  const s = await api("GET", "/api/meet-scraper/status/" + ms.jobKey);
  msSetProgress(s.progress || 0, s.message || "");
  if (s.running) { document.getElementById("msRunBtn").disabled = true; msPoll(); }
  else if (s.ready) { msSetProgress(100, "✅ Done — your CSV is ready."); document.getElementById("msDownload").style.display = ""; }
}

function msSetProgress(pct, msg) {
  const fill = document.getElementById("msProgressFill");
  const msgEl = document.getElementById("msProgressMsg");
  if (fill)  fill.style.width = Math.min(100, pct) + "%";
  if (msgEl) msgEl.textContent = msg;
}

// ===========================
// COLLEGE SCRAPER
// ===========================
const cs = {
  selectedEvents: new Set(),
  allEvents: [],
  jobKey: null,
  pollTimer: null,
  teamIds: [""],   // list of team ID strings
};

async function renderCollegeScraperView() {
  const main = document.getElementById("mainPanel");

  if (!cs.allEvents.length) {
    try {
      const res = await fetch("/api/college-scraper/events");
      cs.allEvents = await res.json();
    } catch (_) {
      main.innerHTML = '<div class="empty-state"><div class="empty-title">Failed to load event list.</div></div>';
      return;
    }
  }

  main.innerHTML = "";
  const panel = document.createElement("div");
  panel.className = "ms-panel";
  panel.innerHTML = `
    <div class="ms-title">College Scraper</div>
    <div class="ms-desc">Enter a college's Athletic.net team ID and select a gender.
      The scraper will visit each athlete's high-school pages and pull their HS PRs
      for the selected events, then give you a CSV ready to download.</div>

    <div class="ms-form-row">
      <div class="ms-field">
        <div class="ms-label">Gender</div>
        <select class="ms-select" id="csGender">
          <option value="M">Men</option>
          <option value="F">Women</option>
        </select>
      </div>
    </div>

    <div class="ms-section-label">College Team IDs</div>
    <div id="csTeamList"></div>
    <button class="cs-add-btn" id="csAddTeam">+ Add School</button>

    <div class="ms-section-label">Events to scrape</div>
    <div class="ms-chips" id="csChips"></div>
    <div class="ms-chip-links">
      <span class="ms-chip-link" id="csSelectAll">Select all</span>
      <span class="ms-chip-link-sep">·</span>
      <span class="ms-chip-link" id="csClearAll">Clear all</span>
    </div>

    <div class="ms-actions">
      <button class="ms-run-btn" id="csRunBtn">Run Scraper</button>
    </div>

    <div id="csProgress" style="display:none;">
      <div class="ms-progress-track"><div class="ms-progress-fill" id="csProgressFill"></div></div>
      <div class="ms-progress-msg" id="csProgressMsg"></div>
    </div>

    <div id="csDownload" style="display:none;">
      <button class="ms-download-btn" id="csDownloadBtn">⬇ Download CSV</button>
    </div>
  `;
  main.appendChild(panel);

  // Build team ID list
  csRenderTeamList();
  document.getElementById("csAddTeam").onclick = () => {
    cs.teamIds.push("");
    csRenderTeamList();
  };

  const chipsEl = document.getElementById("csChips");
  cs.allEvents.forEach(ev => {
    const chip = document.createElement("button");
    chip.className = "ms-chip" + (cs.selectedEvents.has(ev) ? " ms-chip-on" : "");
    chip.textContent = ev;
    chip.onclick = () => {
      const on = chip.classList.toggle("ms-chip-on");
      on ? cs.selectedEvents.add(ev) : cs.selectedEvents.delete(ev);
    };
    chipsEl.appendChild(chip);
  });

  document.getElementById("csSelectAll").onclick = () =>
    chipsEl.querySelectorAll(".ms-chip").forEach(c => { c.classList.add("ms-chip-on"); cs.selectedEvents.add(c.textContent); });
  document.getElementById("csClearAll").onclick = () =>
    chipsEl.querySelectorAll(".ms-chip").forEach(c => { c.classList.remove("ms-chip-on"); cs.selectedEvents.clear(); });

  document.getElementById("csRunBtn").onclick = startCollegeScrape;
  document.getElementById("csDownloadBtn").onclick = () => {
    if (cs.jobKey) window.location.href = "/api/college-scraper/download/" + cs.jobKey;
  };

  if (cs.jobKey) { document.getElementById("csProgress").style.display = ""; csRestoreStatus(); }
}

function csRenderTeamList() {
  const list = document.getElementById("csTeamList");
  if (!list) return;
  list.innerHTML = "";
  cs.teamIds.forEach((val, idx) => {
    const row = document.createElement("div");
    row.className = "cs-team-row";

    const inp = document.createElement("input");
    inp.className = "ms-input";
    inp.type = "text";
    inp.placeholder = "e.g. 21486";
    inp.value = val;
    inp.oninput = e => { cs.teamIds[idx] = e.target.value.trim(); };

    const removeBtn = document.createElement("button");
    removeBtn.className = "cs-remove-btn";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove";
    removeBtn.onclick = () => {
      if (cs.teamIds.length === 1) return; // keep at least one
      cs.teamIds.splice(idx, 1);
      csRenderTeamList();
    };

    row.appendChild(inp);
    row.appendChild(removeBtn);
    list.appendChild(row);
  });
}

async function startCollegeScrape() {
  const teamIds = cs.teamIds.filter(id => id.trim());
  const gender  = document.getElementById("csGender").value;
  if (!teamIds.length)         { showToast("Enter at least one team ID", "error"); return; }
  if (!cs.selectedEvents.size) { showToast("Select at least one event", "error"); return; }

  clearInterval(cs.pollTimer);
  csSetProgress(0, "Starting...");
  document.getElementById("csProgress").style.display = "";
  document.getElementById("csDownload").style.display = "none";
  document.getElementById("csRunBtn").disabled = true;

  const res = await api("POST", "/api/college-scraper/run", {
    team_ids: teamIds, gender, events: Array.from(cs.selectedEvents)
  });
  if (res.error) { showToast(res.error, "error"); document.getElementById("csRunBtn").disabled = false; return; }
  cs.jobKey = res.job_key;
  csPoll();
}

function csPoll() {
  cs.pollTimer = setInterval(async () => {
    const s = await api("GET", "/api/college-scraper/status/" + cs.jobKey);
    csSetProgress(s.progress || 0, s.message || "");
    if (!s.running) {
      clearInterval(cs.pollTimer);
      const btn = document.getElementById("csRunBtn");
      if (btn) btn.disabled = false;
      if (s.ready) {
        csSetProgress(100, "✅ Done — your CSV is ready.");
        const dl = document.getElementById("csDownload");
        if (dl) dl.style.display = "";
      } else if (s.error) {
        csSetProgress(s.progress || 0, "❌ " + s.error);
      }
    }
  }, 2000);
}

async function csRestoreStatus() {
  const s = await api("GET", "/api/college-scraper/status/" + cs.jobKey);
  csSetProgress(s.progress || 0, s.message || "");
  if (s.running) { document.getElementById("csRunBtn").disabled = true; csPoll(); }
  else if (s.ready) { csSetProgress(100, "✅ Done — your CSV is ready."); document.getElementById("csDownload").style.display = ""; }
}

function csSetProgress(pct, msg) {
  const fill  = document.getElementById("csProgressFill");
  const msgEl = document.getElementById("csProgressMsg");
  if (fill)  fill.style.width = Math.min(100, pct) + "%";
  if (msgEl) msgEl.textContent = msg;
}

// ===========================
// CREDENTIALS
// ===========================

async function renderCredsView() {
  const main = document.getElementById("mainPanel");
  main.innerHTML = "";
  const panel = document.createElement("div");
  panel.className = "ms-panel";

  let statusHtml = '<div class="creds-status creds-status-loading">Checking credential status...</div>';

  panel.innerHTML = `
    <div class="ms-title">Athletic.net Credentials</div>
    <div class="ms-desc">
      The scraper needs your Athletic.net session cookie and site-roles token to make API calls.
      Both expire periodically — paste fresh values here when scraping stops working.<br><br>
      <strong>How to get them:</strong><br>
      1. Open <strong>athletic.net</strong> in your browser and log in.<br>
      2. Press <strong>F12</strong> → Network tab → filter by <strong>Fetch/XHR</strong>.<br>
      3. Click any request to <code>www.athletic.net</code>.<br>
      4. Under <strong>Request Headers</strong>, copy the full value of <code>cookie</code> and <code>anet-site-roles-token</code>.
    </div>

    <div id="credsStatus">${statusHtml}</div>

    <div class="ms-section-label">Cookie</div>
    <textarea class="creds-textarea" id="credsCookie" placeholder="Paste the full cookie header value here..."></textarea>

    <div class="ms-section-label">anet-site-roles-token</div>
    <textarea class="creds-textarea" id="credsToken" placeholder="Paste the anet-site-roles-token value here..."></textarea>

    <div class="ms-actions">
      <button class="ms-run-btn" id="credsSaveBtn">Save Credentials</button>
    </div>
  `;
  main.appendChild(panel);

  document.getElementById("credsSaveBtn").onclick = saveCreds;

  // Load current status
  try {
    const s = await api("GET", "/api/anet-creds/status");
    const statusEl = document.getElementById("credsStatus");
    if (!statusEl) return;
    if (!s.configured) {
      statusEl.innerHTML = '<div class="creds-status creds-status-error">⚠ No credentials saved. Enter values below to get started.</div>';
    } else if (s.expired) {
      const exp = s.expires ? new Date(s.expires).toLocaleString() : "unknown";
      statusEl.innerHTML = `<div class="creds-status creds-status-error">❌ Credentials expired at ${exp}. Paste fresh values below.</div>`;
    } else {
      const exp = s.expires ? new Date(s.expires).toLocaleString() : "unknown";
      statusEl.innerHTML = `<div class="creds-status creds-status-ok">✅ Credentials valid — token expires ${exp}.</div>`;
    }
  } catch (_) {
    const statusEl = document.getElementById("credsStatus");
    if (statusEl) statusEl.innerHTML = '<div class="creds-status creds-status-error">Could not reach server.</div>';
  }
}

async function saveCreds() {
  const token   = document.getElementById("credsToken").value.trim();
  const cookies = document.getElementById("credsCookie").value.trim();
  if (!token)   { showToast("Paste the anet-site-roles-token", "error"); return; }
  if (!cookies) { showToast("Paste the cookie string", "error"); return; }

  const btn = document.getElementById("credsSaveBtn");
  btn.disabled = true;
  btn.textContent = "Saving...";

  const res = await api("POST", "/api/anet-creds", { token, cookies });
  btn.disabled = false;
  btn.textContent = "Save Credentials";

  if (res.error) {
    showToast(res.error, "error");
  } else {
    showToast("Credentials saved!", "success");
    // Re-render to refresh the status banner
    renderCredsView();
  }
}

// ===========================
// Clovis Conversions
// ===========================
const xcs = {
  jobKey: null,
  pollTimer: null,
  teamIds: [""],
};

function renderXCScraperView() {
  const main = document.getElementById("mainPanel");
  main.innerHTML = "";
  const panel = document.createElement("div");
  panel.className = "ms-panel";
  panel.innerHTML = `
    <div class="ms-title">Clovis Conversions</div>
    <div class="ms-desc">Enter one or more Athletic.net team IDs and pick a gender.
      The scraper pulls each team's XC season bests and outputs athletes who have
      both a 5000m and 3-mile PB. All times are in total seconds.</div>

    <div class="ms-form-row">
      <div class="ms-field">
        <div class="ms-label">Gender</div>
        <select class="ms-select" id="xcsGender">
          <option value="M">Boys</option>
          <option value="F">Girls</option>
        </select>
      </div>
    </div>

    <div class="ms-section-label">Team IDs</div>
    <div id="xcsTeamList"></div>
    <button class="cs-add-btn" id="xcsAddTeam">+ Add Team</button>

    <div class="ms-actions">
      <button class="ms-run-btn" id="xcsRunBtn">Run Scraper</button>
    </div>

    <div id="xcsProgress" style="display:none;">
      <div class="ms-progress-track"><div class="ms-progress-fill" id="xcsProgressFill"></div></div>
      <div class="ms-progress-msg" id="xcsProgressMsg"></div>
    </div>

    <div id="xcsDownload" style="display:none;">
      <button class="ms-download-btn" id="xcsDownloadBtn">⬇ Download CSV</button>
    </div>
  `;
  main.appendChild(panel);

  xcsRenderTeamList();
  document.getElementById("xcsAddTeam").onclick = () => { xcs.teamIds.push(""); xcsRenderTeamList(); };
  document.getElementById("xcsRunBtn").onclick = startXCScrape;
  document.getElementById("xcsDownloadBtn").onclick = () => {
    if (xcs.jobKey) window.location.href = "/api/xc-scraper/download/" + xcs.jobKey;
  };

  if (xcs.jobKey) { document.getElementById("xcsProgress").style.display = ""; xcsRestoreStatus(); }
}

function xcsRenderTeamList() {
  const list = document.getElementById("xcsTeamList");
  if (!list) return;
  list.innerHTML = "";
  xcs.teamIds.forEach((val, idx) => {
    const row = document.createElement("div");
    row.className = "cs-team-row";

    const inp = document.createElement("input");
    inp.className = "ms-input";
    inp.type = "text";
    inp.placeholder = "e.g. 1537";
    inp.value = val;
    inp.oninput = e => { xcs.teamIds[idx] = e.target.value.trim(); };

    const removeBtn = document.createElement("button");
    removeBtn.className = "cs-remove-btn";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove";
    removeBtn.onclick = () => {
      if (xcs.teamIds.length === 1) return;
      xcs.teamIds.splice(idx, 1);
      xcsRenderTeamList();
    };

    row.appendChild(inp);
    row.appendChild(removeBtn);
    list.appendChild(row);
  });
}

async function startXCScrape() {
  const teamIds = xcs.teamIds.filter(id => id.trim());
  const gender  = document.getElementById("xcsGender").value;

  if (!teamIds.length) { showToast("Enter at least one team ID", "error"); return; }

  clearInterval(xcs.pollTimer);
  xcsSetProgress(0, "Starting...");
  document.getElementById("xcsProgress").style.display = "";
  document.getElementById("xcsDownload").style.display = "none";
  document.getElementById("xcsRunBtn").disabled = true;

  const res = await api("POST", "/api/xc-scraper/run", { team_ids: teamIds, gender });
  if (res.error) { showToast(res.error, "error"); document.getElementById("xcsRunBtn").disabled = false; return; }
  xcs.jobKey = res.job_key;
  xcsPoll();
}

function xcsPoll() {
  xcs.pollTimer = setInterval(async () => {
    const s = await api("GET", "/api/xc-scraper/status/" + xcs.jobKey);
    xcsSetProgress(s.progress || 0, s.message || "");
    if (!s.running) {
      clearInterval(xcs.pollTimer);
      const btn = document.getElementById("xcsRunBtn");
      if (btn) btn.disabled = false;
      if (s.ready) {
        xcsSetProgress(100, "✅ Done — your CSV is ready.");
        const dl = document.getElementById("xcsDownload");
        if (dl) dl.style.display = "";
      } else if (s.error) {
        xcsSetProgress(s.progress || 0, "❌ " + s.error);
      }
    }
  }, 2000);
}

async function xcsRestoreStatus() {
  const s = await api("GET", "/api/xc-scraper/status/" + xcs.jobKey);
  xcsSetProgress(s.progress || 0, s.message || "");
  if (s.running) { document.getElementById("xcsRunBtn").disabled = true; xcsPoll(); }
  else if (s.ready) { xcsSetProgress(100, "✅ Done — your CSV is ready."); document.getElementById("xcsDownload").style.display = ""; }
}

function xcsSetProgress(pct, msg) {
  const fill  = document.getElementById("xcsProgressFill");
  const msgEl = document.getElementById("xcsProgressMsg");
  if (fill)  fill.style.width = Math.min(100, pct) + "%";
  if (msgEl) msgEl.textContent = msg;
}

// ===========================
// XC MEET SIMULATOR
// ===========================
const xcsim = {
  conferenceId: null,
  activeTab: "preview",
  gender: "M",
  data: null,
  placements: {},       // "preview_M" -> [id, ...] or null
  scoreOverrides: {},   // "preview_M" -> {team_id: score, ...}
  hiddenLeagues: new Set(),
  conferences: [],
  syncJobs: {},
  syncTimers: {},
  rosterTeamId: null,
};
let xcDragSrcFull = null;
let xcWasDragged = false;

// ── Time helpers ──────────────────────────────

function formatXCTime(seconds) {
  if (seconds == null) return "—";
  const m = Math.floor(seconds / 60);
  const s = (seconds % 60).toFixed(1);
  return m + ":" + (parseFloat(s) < 10 ? "0" + s : s);
}

function parseXCTime(str) {
  str = (str || "").trim();
  if (!str) return null;
  if (/^\d+(\.\d+)?$/.test(str)) return parseFloat(str);
  const parts = str.match(/^(\d+):(\d+(?:\.\d+)?)$/);
  if (parts) return parseInt(parts[1], 10) * 60 + parseFloat(parts[2]);
  return null;
}

function xcPlacementKey() {
  return xcsim.activeTab + "_" + xcsim.gender;
}

function getXCPlacementForTab(tab, gender) {
  const key = tab + "_" + gender;
  const raw = xcsim.placements[key] != null ? xcsim.placements[key] : xcDefaultPlacement(gender);
  return xcApplyCap(raw, gender, tab === "noseniors");
}

function getXCCurrentPlacement() {
  return getXCPlacementForTab(xcsim.activeTab, xcsim.gender);
}

function xcDefaultPlacement(gender) {
  if (!xcsim.data) return [];
  const athletes = [];
  (xcsim.data.leagues || []).forEach(lg =>
    (lg.teams || []).forEach(t =>
      (t.athletes[gender] || []).forEach(a => athletes.push(a))
    )
  );
  athletes.sort((a, b) => {
    if (a.three_mile_seconds == null) return 1;
    if (b.three_mile_seconds == null) return -1;
    return a.three_mile_seconds - b.three_mile_seconds;
  });
  return athletes.map(a => a.id);
}

function isSenior(grade) {
  return grade === "SR" || grade === "12";
}

function buildXCAthleteById(gender) {
  const byId = {};
  (xcsim.data.leagues || []).forEach(lg =>
    (lg.teams || []).forEach(t =>
      (t.athletes[gender] || []).forEach(a => {
        byId[a.id] = { ...a, team: t, league_id: lg.id };
      })
    )
  );
  return byId;
}

function xcApplyCap(ids, gender, filterSeniors) {
  if (!xcsim.data) return ids;
  const byId = buildXCAthleteById(gender);
  const teamCount = {};
  const result = [];
  for (const aid of ids) {
    const info = byId[aid];
    if (!info) continue;
    if (info.is_injured) continue;
    if (filterSeniors && isSenior(info.grade)) continue;
    const tid = info.team.id;
    const cnt = teamCount[tid] || 0;
    if (cnt < 7) {
      result.push(aid);
      teamCount[tid] = cnt + 1;
    }
  }
  return result;
}

// ── Scoring (client-side) ─────────────────────

function computeXCScores(athleteIds) {
  if (!xcsim.data || !athleteIds || !athleteIds.length) return { conference: {}, leagues: {} };
  const teamForAthlete = {};
  const leagueForTeam = {};
  (xcsim.data.leagues || []).forEach(lg =>
    (lg.teams || []).forEach(t => {
      leagueForTeam[t.id] = lg.id;
      ["M", "F"].forEach(g =>
        (t.athletes[g] || []).forEach(a => { teamForAthlete[a.id] = t.id; })
      );
    })
  );
  const confScores = {}, confCounts = {};
  athleteIds.forEach((aid, idx) => {
    const tid = teamForAthlete[aid];
    if (!tid) return;
    const cnt = confCounts[tid] || 0;
    if (cnt < 5) {
      confScores[tid] = (confScores[tid] || 0) + (idx + 1);
      confCounts[tid] = cnt + 1;
    }
  });
  const leagueScores = {};
  (xcsim.data.leagues || []).forEach(lg => {
    const lgAthletes = athleteIds.filter(aid => leagueForTeam[teamForAthlete[aid]] === lg.id);
    const lgScores = {}, lgCounts = {};
    lgAthletes.forEach((aid, idx) => {
      const tid = teamForAthlete[aid];
      const cnt = lgCounts[tid] || 0;
      if (cnt < 5) {
        lgScores[tid] = (lgScores[tid] || 0) + (idx + 1);
        lgCounts[tid] = cnt + 1;
      }
    });
    leagueScores[lg.id] = lgScores;
  });
  return { conference: confScores, leagues: leagueScores };
}

function computeXCTotalScores(gender) {
  const previewPlacement = getXCPlacementForTab("preview", gender);
  const finalsPlacement  = getXCPlacementForTab("finals", gender);
  const previewScores = computeXCScores(previewPlacement);
  const finalsScores  = computeXCScores(finalsPlacement);
  const overrides = xcsim.scoreOverrides["preview_" + gender] || {};

  const confTotal = {};
  const allTids = new Set([...Object.keys(previewScores.conference), ...Object.keys(finalsScores.conference)]);
  allTids.forEach(tid => {
    const prev = overrides[tid] != null ? Number(overrides[tid]) : (previewScores.conference[tid] ?? null);
    const fin  = finalsScores.conference[tid] ?? null;
    if (prev != null || fin != null) confTotal[tid] = (prev ?? 0) + (fin ?? 0);
  });

  const leagueTotal = {};
  (xcsim.data.leagues || []).forEach(lg => {
    leagueTotal[lg.id] = {};
    const prevLg = previewScores.leagues[lg.id] || {};
    const finLg  = finalsScores.leagues[lg.id]  || {};
    const lgTids = new Set([...Object.keys(prevLg), ...Object.keys(finLg)]);
    lgTids.forEach(tid => {
      const prev = overrides[tid] != null ? Number(overrides[tid]) : (prevLg[tid] ?? null);
      const fin  = finLg[tid] ?? null;
      if (prev != null || fin != null) leagueTotal[lg.id][tid] = (prev ?? 0) + (fin ?? 0);
    });
  });

  return { conference: confTotal, leagues: leagueTotal };
}

async function saveXCScoreOverrides(gender) {
  await api("POST", `/api/xc/conferences/${xcsim.conferenceId}/score-overrides`, {
    gender,
    scores: xcsim.scoreOverrides["preview_" + gender] || {},
  });
}

async function loadXCAllScoreOverrides() {
  if (!xcsim.data) return;
  const confId = xcsim.conferenceId;
  await Promise.all(
    ["M", "F"].map(g =>
      api("GET", `/api/xc/conferences/${confId}/score-overrides?gender=${g}`)
        .then(res => { xcsim.scoreOverrides["preview_" + g] = res.scores || {}; })
    )
  );
}

function renderXCTotalView(container) {
  const scores = computeXCTotalScores(xcsim.gender);
  const wrap = document.createElement("div");
  wrap.className = "xcsim-total-wrap";
  (xcsim.data.leagues || []).forEach(lg => {
    wrap.appendChild(buildXCScoreboard(lg.name, scores.leagues[lg.id] || {}, lg.id));
  });
  if ((xcsim.data.leagues || []).length > 1) {
    wrap.appendChild(buildXCScoreboard("Conference", scores.conference, null));
  }
  container.appendChild(wrap);
}

function renderXCRosterView(container) {
  const leagues = xcsim.data.leagues || [];
  // Collect all teams across all leagues
  const allTeams = [];
  leagues.forEach(lg => (lg.teams || []).forEach(t => allTeams.push(t)));

  // Ensure a valid team is selected
  if (!xcsim.rosterTeamId || !allTeams.find(t => t.id === xcsim.rosterTeamId)) {
    xcsim.rosterTeamId = allTeams.length ? allTeams[0].id : null;
  }

  const wrap = document.createElement("div");
  wrap.className = "xc-roster-wrap";

  // Team picker
  const picker = document.createElement("div");
  picker.className = "xc-roster-picker";
  allTeams.forEach(t => {
    const btn = document.createElement("button");
    btn.className = "xcsim-filter-btn" + (t.id === xcsim.rosterTeamId ? " active" : "");
    btn.textContent = t.name || ("Team " + t.id);
    btn.onclick = () => { xcsim.rosterTeamId = t.id; renderXCConferenceView(); };
    picker.appendChild(btn);
  });
  wrap.appendChild(picker);

  // Athlete list for selected team
  const team = allTeams.find(t => t.id === xcsim.rosterTeamId);
  const athletes = (team && team.athletes[xcsim.gender]) || [];

  if (!athletes.length) {
    const empty = document.createElement("div");
    empty.className = "xcsim-empty";
    empty.textContent = "No athletes found. Sync this team to load the roster.";
    wrap.appendChild(empty);
  } else {
    const list = document.createElement("div");
    list.className = "xc-roster-list";

    athletes.forEach((info, idx) => {
      const card = document.createElement("div");
      card.className = "xc-card" + (info.is_injured ? " xc-card-injured" : "");

      const placeEl = document.createElement("div");
      placeEl.className = "xc-card-place";
      placeEl.textContent = idx + 1;

      const logoEl = team.logo_url
        ? Object.assign(document.createElement("img"), { className: "xc-card-logo", src: team.logo_url, alt: "" })
        : Object.assign(document.createElement("div"), {
            className: "xc-card-logo-placeholder",
            textContent: (team.name || "?")[0].toUpperCase(),
          });

      const infoDiv = document.createElement("div");
      infoDiv.className = "xc-card-info";
      infoDiv.innerHTML =
        `<div class="xc-card-name">${info.name || "—"}` +
        (info.is_injured ? ' <span class="athlete-injured-badge">Injured</span>' : "") +
        `</div>` +
        `<div class="xc-card-meta">Gr.&nbsp;${info.grade || "—"}</div>`;

      const prDiv = document.createElement("div");
      prDiv.className = "xc-card-pr-wrap";
      prDiv.innerHTML = `<div class="xc-card-pr">${formatXCTime(info.three_mile_seconds)}</div>`;

      card.appendChild(placeEl);
      card.appendChild(logoEl);
      card.appendChild(infoDiv);
      card.appendChild(prDiv);

      card.addEventListener("click", () => {
        openAthleteDetail({
          id: info.id, name: info.name, team: team.name, grade: info.grade,
          pr: formatXCTime(info.three_mile_seconds), athleticNetId: info.athletic_net_id,
          isInjured: !!info.is_injured, sport: "xc",
          onSavePR: async newPR => {
            const s = parseXCTime(newPR);
            if (s == null) return false;
            const res = await api("PATCH", `/api/xc/athletes/${info.id}`, { three_mile_seconds: s });
            if (res.ok) { info.three_mile_seconds = s; renderXCConferenceView(); }
            return !!res.ok;
          },
          onToggleInjured: async injured => {
            if (!info.athletic_net_id) return;
            await api("PATCH", `/api/athlete-metadata/${info.athletic_net_id}`, { is_injured: injured ? 1 : 0 });
            info.is_injured = injured ? 1 : 0;
            renderXCConferenceView();
          },
        });
      });
      list.appendChild(card);
    });
    wrap.appendChild(list);
  }

  container.appendChild(wrap);
}

// ── Sidebar ───────────────────────────────────

async function loadXCConferences() {
  xcsim.conferences = await api("GET", "/api/xc/conferences");
  renderXCSidebar();
}

function renderXCSidebar() {
  const el = document.getElementById("sidebarScroll");
  el.innerHTML = "";
  if (!xcsim.conferences.length) {
    el.innerHTML = '<div style="padding:16px;font-size:12px;color:#bbb;text-align:center;">No conferences yet.<br>Click + to create one.</div>';
    return;
  }
  xcsim.conferences.forEach(conf => {
    const row = document.createElement("div");
    row.className = "league-name-row" + (xcsim.conferenceId === conf.id ? " active" : "");
    const nameSpan = document.createElement("span");
    nameSpan.textContent = conf.name;
    nameSpan.style.flex = "1";
    const delBtn = document.createElement("button");
    delBtn.className = "league-delete-btn";
    delBtn.title = "Delete";
    delBtn.textContent = "✕";
    delBtn.onclick = e => { e.stopPropagation(); confirmDeleteXCConference(conf); };
    row.appendChild(nameSpan);
    row.appendChild(delBtn);
    row.onclick = () => openXCConference(conf.id);
    el.appendChild(row);
  });
}

async function openXCConference(confId) {
  xcsim.conferenceId = confId;
  xcsim.data = null;
  xcsim.placements = {};
  xcsim.scoreOverrides = {};
  xcsim.hiddenLeagues.clear();
  renderXCSidebar();
  document.getElementById("mainPanel").innerHTML =
    '<div class="empty-state"><div class="empty-title">Loading...</div></div>';
  xcsim.data = await api("GET", "/api/xc/conferences/" + confId);
  await Promise.all([loadXCAllPlacements(), loadXCAllScoreOverrides()]);
  setMobileTitle((xcsim.data && xcsim.data.name) || "XC Conference");
  closeSidebar();
  renderXCConferenceView();
}

async function loadXCAllPlacements() {
  if (!xcsim.data) return;
  const confId = xcsim.conferenceId;
  await Promise.all(
    ["preview", "finals", "noseniors"].flatMap(mt =>
      ["M", "F"].map(g =>
        api("GET", `/api/xc/conferences/${confId}/placements?meet_type=${mt}&gender=${g}`)
          .then(res => { xcsim.placements[mt + "_" + g] = res.athlete_ids; })
      )
    )
  );
}

function xcUpdateAthleteInData(athleteId, updates) {
  if (!xcsim.data) return;
  (xcsim.data.leagues || []).forEach(lg =>
    (lg.teams || []).forEach(t =>
      ["M", "F"].forEach(g =>
        (t.athletes[g] || []).forEach(a => {
          if (a.id === athleteId) Object.assign(a, updates);
        })
      )
    )
  );
}

// ── Main Conference View ──────────────────────

function renderXCConferenceView() {
  const main = document.getElementById("mainPanel");
  if (!xcsim.data) return;
  main.innerHTML = "";

  const panel = document.createElement("div");
  panel.className = "xcsim-panel";

  // Header: title + gender toggle
  const header = document.createElement("div");
  header.className = "xcsim-header";
  const titleEl = document.createElement("div");
  titleEl.className = "xcsim-title";
  titleEl.textContent = xcsim.data.name;
  const genderDiv = document.createElement("div");
  genderDiv.className = "xcsim-gender-toggle";
  ["M", "F"].forEach(g => {
    const btn = document.createElement("button");
    btn.className = "xcsim-gender-btn" + (xcsim.gender === g ? " active" : "");
    btn.textContent = g === "M" ? "Boys" : "Girls";
    btn.onclick = () => { xcsim.gender = g; renderXCConferenceView(); };
    genderDiv.appendChild(btn);
  });
  header.appendChild(titleEl);
  header.appendChild(genderDiv);
  panel.appendChild(header);

  // Tab bar
  const tabBar = document.createElement("div");
  tabBar.className = "xcsim-tabs";
  [["preview", "Preview"], ["finals", "Finals"], ["total", "Total"], ["noseniors", "No Seniors"], ["roster", "Roster"]].forEach(([id, label]) => {
    const btn = document.createElement("button");
    btn.className = "xcsim-tab" + (xcsim.activeTab === id ? " active" : "");
    btn.textContent = label;
    btn.onclick = () => { xcsim.activeTab = id; renderXCConferenceView(); };
    tabBar.appendChild(btn);
  });
  panel.appendChild(tabBar);

  // League filter (multi-league only, not on Total / No Seniors / Roster tabs)
  const leagues = xcsim.data.leagues || [];
  if (leagues.length > 1 && xcsim.activeTab !== "noseniors" && xcsim.activeTab !== "total" && xcsim.activeTab !== "roster") {
    const filters = document.createElement("div");
    filters.className = "xcsim-filters";
    const allBtn = document.createElement("button");
    allBtn.className = "xcsim-filter-btn" + (!xcsim.hiddenLeagues.size ? " active" : "");
    allBtn.textContent = "All";
    allBtn.onclick = () => { xcsim.hiddenLeagues.clear(); renderXCConferenceView(); };
    filters.appendChild(allBtn);
    leagues.forEach(lg => {
      const btn = document.createElement("button");
      const shown = !xcsim.hiddenLeagues.has(lg.id);
      btn.className = "xcsim-filter-btn" + (shown && xcsim.hiddenLeagues.size ? " active" : "");
      btn.textContent = lg.name;
      btn.onclick = () => {
        if (xcsim.hiddenLeagues.has(lg.id)) {
          xcsim.hiddenLeagues.delete(lg.id);
        } else {
          leagues.forEach(l => l.id === lg.id ? xcsim.hiddenLeagues.delete(l.id) : xcsim.hiddenLeagues.add(l.id));
        }
        renderXCConferenceView();
      };
      filters.appendChild(btn);
    });
    panel.appendChild(filters);
  }

  // Body
  const body = document.createElement("div");
  body.className = "xcsim-body";

  if (xcsim.activeTab === "total") {
    renderXCTotalView(body);
  } else if (xcsim.activeTab === "roster") {
    renderXCRosterView(body);
  } else {
    const listCol = document.createElement("div");
    listCol.className = "xcsim-list-col";
    const listHdr = document.createElement("div");
    listHdr.className = "xcsim-list-header";
    const subText = document.createElement("span");
    subText.className = "xcsim-list-sub";
    subText.textContent = "Drag to reorder · Top 5 score";
    const resetBtn = document.createElement("button");
    resetBtn.className = "xcsim-reset-btn";
    resetBtn.textContent = "↺ Reset";
    resetBtn.onclick = resetXCPlacements;
    listHdr.appendChild(subText);
    listHdr.appendChild(resetBtn);
    listCol.appendChild(listHdr);
    const listEl = document.createElement("div");
    listEl.id = "xcPlacementList";
    listEl.className = "xcsim-list";
    listCol.appendChild(listEl);
    body.appendChild(listCol);

    const sbCol = document.createElement("div");
    sbCol.className = "xcsim-sb-col";
    sbCol.id = "xcScoreboards";
    body.appendChild(sbCol);
  }

  panel.appendChild(body);
  main.appendChild(panel);

  if (xcsim.activeTab !== "total" && xcsim.activeTab !== "roster") {
    renderXCPlacementList();
    renderXCScoreboards();
  }
}

// ── Placement List ────────────────────────────

function renderXCPlacementList() {
  const list = document.getElementById("xcPlacementList");
  if (!list || !xcsim.data) return;
  const masterIds = getXCCurrentPlacement();
  const athleteById = buildXCAthleteById(xcsim.gender);

  list.innerHTML = "";
  if (!masterIds.length) {
    list.innerHTML = '<div class="xcsim-empty">No athletes yet — sync teams to get started.</div>';
    return;
  }

  let visiblePlace = 0;
  masterIds.forEach((aid, fullIdx) => {
    const info = athleteById[aid];
    if (!info) return;
    if (xcsim.hiddenLeagues.has(info.league_id)) return;
    visiblePlace++;

    const placeClass = visiblePlace <= 5 ? "place-" + visiblePlace : "place-n";
    const card = document.createElement("div");
    card.className = "xc-card";
    card.draggable = true;
    card.dataset.fullIdx = fullIdx;

    const logoHtml = info.team.logo_url
      ? `<img class="xc-card-logo" src="${info.team.logo_url}" alt="" onerror="this.style.display='none'">`
      : `<div class="xc-card-logo-placeholder">${(info.team.name || "?")[0].toUpperCase()}</div>`;

    card.innerHTML =
      `<div class="xc-card-place ${placeClass}">${visiblePlace}</div>` +
      logoHtml +
      `<div class="xc-card-info">` +
        `<div class="xc-card-name">${info.name}</div>` +
        `<div class="xc-card-meta">Gr.&nbsp;${info.grade || "—"} &middot; ${info.team.name || "—"}</div>` +
      `</div>` +
      `<div class="xc-card-pr-wrap">` +
        `<div class="xc-card-pr">${formatXCTime(info.three_mile_seconds)}</div>` +
        `<button class="xc-edit-pr-btn" title="Edit time">✎</button>` +
      `</div>`;

    card.querySelector(".xc-edit-pr-btn").addEventListener("click", e => {
      e.stopPropagation();
      startXCPrEdit(info, card);
    });
    card.addEventListener("dragstart", onXCDragStart);
    card.addEventListener("dragover",  onXCDragOver);
    card.addEventListener("dragleave", onXCDragLeave);
    card.addEventListener("drop",      onXCDrop);
    card.addEventListener("dragend",   onXCDragEnd);
    card.addEventListener("click", () => {
      if (!xcWasDragged) openAthleteDetail({
        id: info.id, name: info.name, team: info.team.name, grade: info.grade,
        pr: formatXCTime(info.three_mile_seconds), athleticNetId: info.athletic_net_id,
        isInjured: !!info.is_injured, sport: "xc",
        onSavePR: async newPR => {
          const s = parseXCTime(newPR);
          if (s == null) return false;
          const res = await api("PATCH", `/api/xc/athletes/${info.id}`, { three_mile_seconds: s });
          if (res.ok) { xcUpdateAthleteInData(info.id, { three_mile_seconds: s }); renderXCPlacementList(); renderXCScoreboards(); }
          return !!res.ok;
        },
        onToggleInjured: async injured => {
          if (!info.athletic_net_id) return;
          await api("PATCH", `/api/athlete-metadata/${info.athletic_net_id}`, { is_injured: injured ? 1 : 0 });
          xcUpdateAthleteInData(info.id, { is_injured: injured ? 1 : 0 });
          renderXCConferenceView();
        },
      });
    });
    list.appendChild(card);
  });

  if (!list.children.length) {
    list.innerHTML = '<div class="xcsim-empty">No athletes in the selected leagues yet.</div>';
  }
}

function startXCPrEdit(info, card) {
  const prEl = card.querySelector(".xc-card-pr");
  const editBtn = card.querySelector(".xc-edit-pr-btn");
  const originalSecs = info.three_mile_seconds;
  const originalText = formatXCTime(originalSecs);
  let done = false;

  prEl.textContent = "";
  editBtn.style.display = "none";
  card.draggable = false;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "pr-edit-input";
  input.value = originalText === "—" ? "" : originalText;
  prEl.appendChild(input);
  input.addEventListener("mousedown", e => e.stopPropagation());
  input.focus();
  input.select();

  const finish = save => {
    if (done) return;
    done = true;
    card.draggable = true;
    const newVal = input.value.trim();
    const newSecs = parseXCTime(newVal);
    if (save && newVal && newSecs !== null && newSecs !== originalSecs) {
      api("PATCH", "/api/xc/athletes/" + info.id, { three_mile_seconds: newSecs }).then(res => {
        if (res.ok) {
          info.three_mile_seconds = newSecs;
          prEl.textContent = formatXCTime(newSecs);
          editBtn.style.display = "";
          renderXCScoreboards();
        } else {
          showToast(res.error || "Invalid format", "error");
          prEl.textContent = originalText;
          editBtn.style.display = "";
        }
      });
    } else {
      prEl.textContent = originalText;
      editBtn.style.display = "";
    }
  };

  input.addEventListener("keydown", e => {
    if (e.key === "Enter")  { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

// ── XC Drag & Drop ────────────────────────────

function onXCDragStart(e) {
  xcDragSrcFull = parseInt(this.dataset.fullIdx);
  xcWasDragged = true;
  this.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
}

function onXCDragOver(e) {
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  document.querySelectorAll(".xc-card").forEach(c => c.classList.remove("drag-over"));
  this.classList.add("drag-over");
  return false;
}

function onXCDragLeave() { this.classList.remove("drag-over"); }

function onXCDrop(e) {
  e.preventDefault();
  e.stopPropagation();
  const dropFull = parseInt(this.dataset.fullIdx);
  if (xcDragSrcFull === null || isNaN(dropFull) || xcDragSrcFull === dropFull) return false;

  const key = xcPlacementKey();
  const ids = getXCCurrentPlacement().slice();
  ids.splice(dropFull, 0, ids.splice(xcDragSrcFull, 1)[0]);
  xcsim.placements[key] = ids;

  renderXCPlacementList();
  renderXCScoreboards();
  saveXCPlacements();
  return false;
}

function onXCDragEnd() {
  document.querySelectorAll(".xc-card").forEach(c => { c.classList.remove("dragging"); c.classList.remove("drag-over"); });
  xcDragSrcFull = null;
  setTimeout(() => { xcWasDragged = false; }, 0);
}

// ── Scoreboards ───────────────────────────────

function renderXCScoreboards() {
  const sbCol = document.getElementById("xcScoreboards");
  if (!sbCol || !xcsim.data) return;
  sbCol.innerHTML = "";

  // Team sync section
  const teamsSection = document.createElement("div");
  teamsSection.className = "xc-teams-section";
  const teamsTitleRow = document.createElement("div");
  teamsTitleRow.className = "xc-sb-title-row";
  const teamsTitle = document.createElement("span");
  teamsTitle.textContent = "Teams";
  const arrangeBtn = document.createElement("button");
  arrangeBtn.className = "xc-arrange-btn";
  arrangeBtn.textContent = "⇄ Leagues";
  arrangeBtn.onclick = openXCLeagueArrangeModal;
  teamsTitleRow.appendChild(teamsTitle);
  teamsTitleRow.appendChild(arrangeBtn);
  teamsSection.appendChild(teamsTitleRow);
  (xcsim.data.leagues || []).forEach(lg =>
    (lg.teams || []).forEach(t => {
      const row = document.createElement("div");
      row.className = "xc-team-sync-row";
      const name = document.createElement("span");
      name.className = "xc-team-sync-name";
      name.textContent = t.name;
      const syncBtn = document.createElement("button");
      syncBtn.className = "team-sync-btn";
      syncBtn.textContent = "↻ Sync";
      syncBtn.onclick = () => startXCTeamSync(t.id, t.name);
      row.appendChild(name);
      row.appendChild(syncBtn);
      teamsSection.appendChild(row);
    })
  );
  sbCol.appendChild(teamsSection);

  const scores = computeXCScores(getXCCurrentPlacement());

  if (xcsim.activeTab === "preview") {
    const overrides = xcsim.scoreOverrides["preview_" + xcsim.gender] || {};
    const onEditScore = (teamId, newScore) => {
      xcsim.scoreOverrides["preview_" + xcsim.gender] = xcsim.scoreOverrides["preview_" + xcsim.gender] || {};
      xcsim.scoreOverrides["preview_" + xcsim.gender][teamId] = newScore;
      saveXCScoreOverrides(xcsim.gender);
      renderXCScoreboards();
    };
    (xcsim.data.leagues || []).forEach(lg => {
      const lgScores = { ...(scores.leagues[lg.id] || {}) };
      (lg.teams || []).forEach(t => { if (overrides[t.id] != null) lgScores[t.id] = overrides[t.id]; });
      sbCol.appendChild(buildXCScoreboard(lg.name, lgScores, lg.id, onEditScore));
    });
    if ((xcsim.data.leagues || []).length > 1) {
      const confScores = { ...scores.conference };
      Object.keys(overrides).forEach(tid => { confScores[tid] = overrides[tid]; });
      sbCol.appendChild(buildXCScoreboard("Conference", confScores, null, onEditScore));
    }
  } else if (xcsim.activeTab === "noseniors") {
    sbCol.appendChild(buildXCScoreboard("Conference", scores.conference, null));
  } else {
    (xcsim.data.leagues || []).forEach(lg => {
      sbCol.appendChild(buildXCScoreboard(lg.name, scores.leagues[lg.id] || {}, lg.id));
    });
    if ((xcsim.data.leagues || []).length > 1) {
      sbCol.appendChild(buildXCScoreboard("Conference", scores.conference, null));
    }
  }
}

function buildXCScoreboard(title, scores, leagueId, onEditScore) {
  const teams = [];
  (xcsim.data.leagues || []).forEach(lg => {
    if (leagueId === null || lg.id === leagueId) {
      (lg.teams || []).forEach(t => teams.push(t));
    }
  });
  const ranked = teams.map(t => ({ ...t, score: scores[t.id] != null ? scores[t.id] : null }))
    .sort((a, b) => {
      if (a.score === null && b.score === null) return 0;
      if (a.score === null) return 1;
      if (b.score === null) return -1;
      return a.score - b.score;
    });

  const overrides = onEditScore ? (xcsim.scoreOverrides["preview_" + xcsim.gender] || {}) : {};

  const sb = document.createElement("div");
  sb.className = "xc-scoreboard";
  const rows = ranked.map((t, i) => {
    const isOverride = overrides[t.id] != null;
    const scoreClass = "xc-sb-score" +
      (onEditScore ? " xc-sb-score-editable" : "") +
      (isOverride ? " xc-sb-score-override" : "");
    return `<tr class="${i === 0 && t.score !== null ? "xc-sb-leader" : ""}">` +
      `<td class="xc-sb-rank">${t.score !== null ? i + 1 : "—"}</td>` +
      `<td class="xc-sb-team">${t.name}</td>` +
      `<td class="${scoreClass}" data-team-id="${t.id}">${t.score !== null ? t.score : "—"}</td></tr>`;
  }).join("");
  sb.innerHTML =
    `<div class="xc-sb-title">${title}</div>` +
    `<table class="xc-sb-table"><tbody>${rows}</tbody></table>`;

  if (onEditScore) {
    sb.querySelectorAll(".xc-sb-score-editable").forEach(cell => {
      cell.addEventListener("click", () => {
        const tid = parseInt(cell.dataset.teamId);
        startXCScoreEdit(cell, tid, onEditScore);
      });
    });
  }
  return sb;
}

function startXCScoreEdit(cell, teamId, onSave) {
  if (cell.querySelector("input")) return;
  const current = cell.textContent.trim();
  const currentVal = current === "—" ? "" : current;
  cell.textContent = "";
  const input = document.createElement("input");
  input.type = "number";
  input.className = "xc-score-edit-input";
  input.value = currentVal;
  input.min = 0;
  cell.appendChild(input);
  input.focus();
  input.select();

  let done = false;
  const finish = save => {
    if (done) return;
    done = true;
    const val = parseInt(input.value);
    if (save && !isNaN(val) && val >= 0) {
      onSave(teamId, val);
    } else {
      renderXCScoreboards();
    }
  };
  input.addEventListener("keydown", e => {
    if (e.key === "Enter")  { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
  input.addEventListener("mousedown", e => e.stopPropagation());
}

// ── Save / Reset ──────────────────────────────

async function saveXCPlacements() {
  const key = xcPlacementKey();
  const ids = xcsim.placements[key];
  if (ids == null) return;
  await api("POST", `/api/xc/conferences/${xcsim.conferenceId}/placements`, {
    meet_type: xcsim.activeTab, gender: xcsim.gender, athlete_ids: ids,
  });
}

async function resetXCPlacements() {
  if (!confirm("Reset to default order (fastest first)?")) return;
  const key = xcPlacementKey();
  await api("DELETE", `/api/xc/conferences/${xcsim.conferenceId}/placements?meet_type=${xcsim.activeTab}&gender=${xcsim.gender}`);
  xcsim.placements[key] = null;
  renderXCPlacementList();
  renderXCScoreboards();
}

// ── Team Sync ─────────────────────────────────

async function startXCTeamSync(xcTeamId, teamName) {
  const jobKey = "xcteam_" + xcTeamId;
  showToast("Syncing " + (teamName || "team") + "...");
  const res = await api("POST", "/api/xc/teams/" + xcTeamId + "/sync");
  if (res.error) { showToast(res.error, "error"); return; }

  clearInterval(xcsim.syncTimers[jobKey]);
  xcsim.syncTimers[jobKey] = setInterval(async () => {
    const s = await api("GET", "/api/xc/sync/status/" + jobKey);
    if (!s.running) {
      clearInterval(xcsim.syncTimers[jobKey]);
      if (s.error) {
        showToast("Sync error: " + s.error, "error");
      } else {
        showToast("Synced — " + (s.count || 0) + " athletes loaded", "success");
        xcsim.placements = {};
        xcsim.data = await api("GET", "/api/xc/conferences/" + xcsim.conferenceId);
        await loadXCAllPlacements();
        renderXCConferenceView();
      }
    }
  }, 2000);
}

// ── Athlete Detail Panel ──────────────────────

function openAthleteDetail({ id, name, team, grade, pr, athleticNetId, isInjured, sport, onSavePR, onToggleInjured }) {
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";

  const box = document.createElement("div");
  box.className = "wizard-container athlete-detail-box";

  const header = document.createElement("div");
  header.className = "wizard-header";
  const titleWrap = document.createElement("div");
  titleWrap.style.cssText = "display:flex;flex-direction:column;gap:2px;flex:1;min-width:0;";
  const nameEl = document.createElement("div");
  nameEl.className = "wizard-title";
  nameEl.textContent = name;
  const subEl = document.createElement("div");
  subEl.style.cssText = "font-size:11px;color:#888;";
  subEl.textContent = [team, grade ? "Gr. " + grade : ""].filter(Boolean).join(" · ");
  titleWrap.appendChild(nameEl);
  titleWrap.appendChild(subEl);
  const closeBtn = document.createElement("button");
  closeBtn.className = "modal-close";
  closeBtn.textContent = "✕";
  closeBtn.onclick = () => backdrop.remove();
  header.appendChild(titleWrap);
  header.appendChild(closeBtn);
  box.appendChild(header);

  const body = document.createElement("div");
  body.style.cssText = "padding:16px;display:flex;flex-direction:column;gap:14px;";

  // PR row
  const prRow = document.createElement("div");
  prRow.className = "athlete-detail-row";
  const prLabel = document.createElement("div");
  prLabel.className = "athlete-detail-label";
  prLabel.textContent = sport === "xc" ? "3-Mile PR" : "PR";
  const prVal = document.createElement("div");
  prVal.className = "athlete-detail-pr";
  prVal.textContent = pr || "—";
  const prEditBtn = document.createElement("button");
  prEditBtn.className = "xc-edit-pr-btn";
  prEditBtn.style.opacity = "1";
  prEditBtn.title = "Edit";
  prEditBtn.textContent = "✎";
  prEditBtn.onclick = () => startDetailPrEdit(prVal, pr, prEditBtn, onSavePR);
  prRow.appendChild(prLabel);
  const prRight = document.createElement("div");
  prRight.style.cssText = "display:flex;align-items:center;gap:6px;";
  prRight.appendChild(prVal);
  prRight.appendChild(prEditBtn);
  prRow.appendChild(prRight);
  body.appendChild(prRow);

  // Notes
  const notesRow = document.createElement("div");
  notesRow.className = "athlete-detail-col";
  const notesLabel = document.createElement("div");
  notesLabel.className = "athlete-detail-label";
  notesLabel.textContent = "Notes";
  const notesArea = document.createElement("textarea");
  notesArea.className = "athlete-detail-notes";
  notesArea.placeholder = "Add notes…";
  notesArea.rows = 3;
  if (athleticNetId) {
    api("GET", `/api/athlete-metadata/${athleticNetId}`)
      .then(res => { notesArea.value = res.notes || ""; });
  }
  notesArea.addEventListener("blur", () => {
    if (!athleticNetId) return;
    api("PATCH", `/api/athlete-metadata/${athleticNetId}`, { notes: notesArea.value });
  });
  notesRow.appendChild(notesLabel);
  notesRow.appendChild(notesArea);
  body.appendChild(notesRow);

  // Injured toggle
  const injRow = document.createElement("div");
  injRow.className = "athlete-detail-row";
  const injLabel = document.createElement("div");
  injLabel.className = "athlete-detail-label";
  injLabel.textContent = "Status";
  const injToggle = document.createElement("button");
  injToggle.className = "athlete-inj-btn" + (isInjured ? " injured" : "");
  injToggle.textContent = isInjured ? "Injured / DNS" : "Active";
  injToggle.onclick = async () => {
    const nowInjured = !injToggle.classList.contains("injured");
    injToggle.classList.toggle("injured", nowInjured);
    injToggle.textContent = nowInjured ? "Injured / DNS" : "Active";
    await onToggleInjured(nowInjured);
  };
  if (!athleticNetId) injToggle.disabled = true;
  injRow.appendChild(injLabel);
  injRow.appendChild(injToggle);
  body.appendChild(injRow);

  // Athletic.net link
  if (athleticNetId) {
    const linkPath = sport === "xc" ? "cross-country" : "track-and-field";
    const link = document.createElement("a");
    link.href = `https://www.athletic.net/athlete/${athleticNetId}/${linkPath}/all`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.className = "athlete-detail-link";
    link.textContent = "↗ View on Athletic.net";
    body.appendChild(link);
  }

  box.appendChild(body);
  backdrop.appendChild(box);
  document.body.appendChild(backdrop);
  backdrop.onclick = e => { if (e.target === backdrop) backdrop.remove(); };
}

function startDetailPrEdit(prEl, originalPR, editBtn, onSave) {
  if (prEl.querySelector("input")) return;
  let currentPR = originalPR;
  prEl.textContent = "";
  editBtn.style.display = "none";
  const input = document.createElement("input");
  input.type = "text";
  input.className = "pr-edit-input";
  input.value = currentPR === "—" ? "" : (currentPR || "");
  prEl.appendChild(input);
  input.focus();
  input.select();

  let done = false;
  const finish = async save => {
    if (done) return;
    done = true;
    const val = input.value.trim();
    if (save && val) {
      const ok = await onSave(val);
      if (ok) currentPR = val;
      prEl.textContent = ok ? val : (currentPR || "—");
    } else {
      prEl.textContent = currentPR || "—";
    }
    editBtn.style.display = "";
    editBtn.onclick = () => startDetailPrEdit(prEl, currentPR, editBtn, onSave);
  };
  input.addEventListener("keydown", e => {
    if (e.key === "Enter")  { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

// ── League Arrange ────────────────────────────

function openXCLeagueArrangeModal() {
  const leagues = xcsim.data.leagues || [];
  const changes = {}; // teamId -> newLeagueId

  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";

  const box = document.createElement("div");
  box.className = "wizard-container";
  box.style.cssText = "width:400px;max-height:80vh;display:flex;flex-direction:column;";

  const header = document.createElement("div");
  header.className = "wizard-header";
  const titleEl = document.createElement("div");
  titleEl.className = "wizard-title";
  titleEl.textContent = "Rearrange Teams";
  const closeBtn = document.createElement("button");
  closeBtn.className = "modal-close";
  closeBtn.textContent = "✕";
  closeBtn.onclick = () => backdrop.remove();
  header.appendChild(titleEl);
  header.appendChild(closeBtn);
  box.appendChild(header);

  const body = document.createElement("div");
  body.style.cssText = "padding:16px;overflow-y:auto;flex:1;display:flex;flex-direction:column;gap:6px;";

  leagues.forEach(lg => {
    const lgLabel = document.createElement("div");
    lgLabel.style.cssText = "font-size:11px;font-weight:600;color:#aaa;text-transform:uppercase;letter-spacing:.05em;margin-top:8px;";
    lgLabel.textContent = lg.name;
    body.appendChild(lgLabel);

    (lg.teams || []).forEach(t => {
      const row = document.createElement("div");
      row.className = "xc-arrange-row";

      const nameEl = document.createElement("span");
      nameEl.className = "xc-arrange-team-name";
      nameEl.textContent = t.name;

      const sel = document.createElement("select");
      sel.className = "xc-arrange-select";
      leagues.forEach(l => {
        const opt = document.createElement("option");
        opt.value = l.id;
        opt.textContent = l.name;
        if (l.id === lg.id) opt.selected = true;
        sel.appendChild(opt);
      });
      sel.onchange = () => {
        const newId = parseInt(sel.value);
        if (newId !== lg.id) changes[t.id] = newId;
        else delete changes[t.id];
      };

      row.appendChild(nameEl);
      row.appendChild(sel);
      body.appendChild(row);
    });
  });
  box.appendChild(body);

  const footer = document.createElement("div");
  footer.style.cssText = "padding:12px 16px;border-top:0.5px solid rgba(0,0,0,0.08);display:flex;gap:8px;justify-content:flex-end;";

  const cancelBtn = document.createElement("button");
  cancelBtn.className = "step-btn secondary";
  cancelBtn.textContent = "Cancel";
  cancelBtn.onclick = () => backdrop.remove();

  const saveBtn = document.createElement("button");
  saveBtn.className = "step-btn";
  saveBtn.textContent = "Save";
  saveBtn.onclick = async () => {
    const entries = Object.entries(changes);
    if (!entries.length) { backdrop.remove(); return; }
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";
    await Promise.all(
      entries.map(([teamId, lgId]) =>
        api("PATCH", `/api/xc/teams/${teamId}`, { league_id: lgId })
      )
    );
    backdrop.remove();
    xcsim.data = await api("GET", "/api/xc/conferences/" + xcsim.conferenceId);
    renderXCConferenceView();
  };

  footer.appendChild(cancelBtn);
  footer.appendChild(saveBtn);
  box.appendChild(footer);

  backdrop.appendChild(box);
  document.body.appendChild(backdrop);
  backdrop.onclick = e => { if (e.target === backdrop) backdrop.remove(); };
}

// ── Conference Delete ─────────────────────────

function confirmDeleteXCConference(conf) {
  if (!confirm('Delete "' + conf.name + '"? This cannot be undone.')) return;
  api("DELETE", "/api/xc/conferences/" + conf.id).then(() => {
    if (xcsim.conferenceId === conf.id) {
      xcsim.conferenceId = null;
      xcsim.data = null;
      document.getElementById("mainPanel").innerHTML =
        '<div class="empty-state"><div class="empty-icon">🏃</div>' +
        '<div class="empty-title">Select a conference</div>' +
        '<div class="empty-sub">Choose from the sidebar or click + to create one.</div></div>';
    }
    showToast(conf.name + " deleted");
    loadXCConferences();
  }).catch(() => showToast("Error deleting conference", "error"));
}

// ── XC Creation Wizard ────────────────────────

let xcWizardStep = 1;
let xcWizardData = { name: "", leagues: [{ name: "", teams: [{ id: "" }] }] };

function openXCWizard() {
  xcWizardStep = 1;
  xcWizardData = { name: "", leagues: [{ name: "", teams: [{ id: "" }] }] };
  renderXCWizard();
  document.getElementById("wizardModal").style.display = "flex";
}

function renderXCWizard() {
  const body = document.getElementById("wizardBody");
  body.innerHTML = "";

  const bar = document.createElement("div");
  bar.style.cssText = "display:flex;gap:8px;align-items:center;margin-bottom:20px;";
  for (let n = 1; n <= 3; n++) {
    const done = n < xcWizardStep, active = n === xcWizardStep;
    const dot = document.createElement("div");
    dot.style.cssText = "width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:500;flex-shrink:0;" +
      "background:" + (done ? "var(--color-success-light)" : active ? "var(--color-blue-light)" : "#f0efea") + ";" +
      "color:" + (done ? "var(--color-success)" : active ? "var(--color-blue-text)" : "#bbb") + ";";
    dot.textContent = done ? "✓" : n;
    bar.appendChild(dot);
    if (n < 3) {
      const line = document.createElement("div");
      line.style.cssText = "flex:1;height:1px;background:" + (n < xcWizardStep ? "var(--color-success)" : "#e8e7e2") + ";";
      bar.appendChild(line);
    }
  }
  body.appendChild(bar);

  if (xcWizardStep === 1) xcWizardStep1(body);
  else if (xcWizardStep === 2) xcWizardStep2(body);
  else xcWizardStep3(body);
}

function xcWizardStep1(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:12px;";
  h.textContent = "Name your conference";
  body.appendChild(h);
  const lbl = document.createElement("div");
  lbl.className = "field-label";
  lbl.textContent = "Conference name";
  body.appendChild(lbl);
  const inp = document.createElement("input");
  inp.type = "text"; inp.id = "xcConfName";
  inp.placeholder = "e.g. Foothill League XC";
  inp.value = xcWizardData.name;
  body.appendChild(inp);
  const btn = document.createElement("button");
  btn.className = "step-btn"; btn.style.marginTop = "14px"; btn.textContent = "Continue →";
  btn.onclick = () => {
    const val = document.getElementById("xcConfName").value.trim();
    if (!val) { showToast("Enter a conference name", "error"); return; }
    xcWizardData.name = val; xcWizardStep = 2; renderXCWizard();
  };
  body.appendChild(btn);
}

function xcWizardStep2(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:4px;";
  h.textContent = "Add leagues and teams";
  body.appendChild(h);
  const sub = document.createElement("div");
  sub.className = "field-label"; sub.style.marginBottom = "12px";
  sub.textContent = "Each league needs a name and at least one Athletic.net team ID.";
  body.appendChild(sub);

  const container = document.createElement("div");
  container.id = "xcLeaguesContainer";
  body.appendChild(container);
  xcRenderLeagueInputs(container);

  const addLgBtn = document.createElement("button");
  addLgBtn.className = "step-btn"; addLgBtn.style.cssText = "margin-top:8px;width:100%;";
  addLgBtn.textContent = "+ Add League";
  addLgBtn.onclick = () => { xcWizardData.leagues.push({ name: "", teams: [{ id: "" }] }); xcRenderLeagueInputs(container); };
  body.appendChild(addLgBtn);

  const btnRow = document.createElement("div");
  btnRow.className = "btn-row"; btnRow.style.marginTop = "16px";
  const back = document.createElement("button");
  back.className = "step-btn"; back.textContent = "← Back";
  back.onclick = () => { xcWizardStep = 1; renderXCWizard(); };
  const cont = document.createElement("button");
  cont.className = "step-btn primary"; cont.textContent = "Continue →";
  cont.onclick = () => {
    for (const lg of xcWizardData.leagues) {
      if (!lg.name.trim()) { showToast("Each league needs a name", "error"); return; }
      if (!lg.teams.some(t => t.id.trim())) { showToast("Each league needs at least one team ID", "error"); return; }
    }
    xcWizardStep = 3; renderXCWizard();
  };
  btnRow.appendChild(back); btnRow.appendChild(cont);
  body.appendChild(btnRow);
}

function xcRenderLeagueInputs(container) {
  container.innerHTML = "";
  xcWizardData.leagues.forEach((league, lgIdx) => {
    const box = document.createElement("div");
    box.className = "xc-wizard-league-box";

    const lgHdr = document.createElement("div");
    lgHdr.className = "xc-wizard-league-header";
    const lgInp = document.createElement("input");
    lgInp.type = "text"; lgInp.className = "ms-input";
    lgInp.placeholder = "League name (e.g. Inland Valley)";
    lgInp.value = league.name;
    lgInp.oninput = e => { xcWizardData.leagues[lgIdx].name = e.target.value.trim(); };
    lgHdr.appendChild(lgInp);
    if (xcWizardData.leagues.length > 1) {
      const rm = document.createElement("button");
      rm.className = "cs-remove-btn"; rm.textContent = "×";
      rm.onclick = () => { xcWizardData.leagues.splice(lgIdx, 1); xcRenderLeagueInputs(container); };
      lgHdr.appendChild(rm);
    }
    box.appendChild(lgHdr);

    const teamsList = document.createElement("div");
    teamsList.className = "xc-wizard-teams";
    league.teams.forEach((team, tIdx) => {
      const row = document.createElement("div"); row.className = "cs-team-row";
      const inp = document.createElement("input");
      inp.className = "ms-input"; inp.type = "text"; inp.placeholder = "Team ID (e.g. 1537)";
      inp.value = team.id;
      inp.oninput = e => { xcWizardData.leagues[lgIdx].teams[tIdx].id = e.target.value.trim(); };
      const rm = document.createElement("button");
      rm.className = "cs-remove-btn"; rm.textContent = "×";
      rm.onclick = () => {
        if (league.teams.length === 1) return;
        xcWizardData.leagues[lgIdx].teams.splice(tIdx, 1); xcRenderLeagueInputs(container);
      };
      row.appendChild(inp); row.appendChild(rm); teamsList.appendChild(row);
    });
    const addT = document.createElement("button");
    addT.className = "cs-add-btn"; addT.style.marginTop = "4px"; addT.textContent = "+ Add Team";
    addT.onclick = () => { xcWizardData.leagues[lgIdx].teams.push({ id: "" }); xcRenderLeagueInputs(container); };
    box.appendChild(teamsList); box.appendChild(addT);
    container.appendChild(box);
  });
}

function xcWizardStep3(body) {
  const h = document.createElement("div");
  h.style.cssText = "font-size:13px;font-weight:500;color:#333;margin-bottom:12px;";
  h.textContent = "Confirm and create";
  body.appendChild(h);

  const nl = document.createElement("div"); nl.className = "field-label"; nl.textContent = "Conference";
  body.appendChild(nl);
  const nd = document.createElement("div"); nd.className = "confirm-league-name"; nd.textContent = xcWizardData.name;
  body.appendChild(nd);

  xcWizardData.leagues.forEach(lg => {
    const ll = document.createElement("div"); ll.className = "field-label"; ll.style.marginTop = "10px";
    ll.textContent = lg.name;
    body.appendChild(ll);
    const td = document.createElement("div"); td.className = "confirm-teams";
    lg.teams.filter(t => t.id.trim()).forEach(t => {
      const row = document.createElement("div"); row.className = "confirm-team-row";
      row.innerHTML = '<span class="confirm-check">✓</span> ID ' + t.id;
      td.appendChild(row);
    });
    body.appendChild(td);
  });

  const note = document.createElement("div"); note.className = "confirm-note"; note.style.marginTop = "12px";
  note.textContent = "After creation, click ↻ Sync next to each team to fetch their athletes.";
  body.appendChild(note);

  const btnRow = document.createElement("div"); btnRow.className = "btn-row";
  const back = document.createElement("button"); back.className = "step-btn"; back.textContent = "← Back";
  back.onclick = () => { xcWizardStep = 2; renderXCWizard(); };
  const create = document.createElement("button"); create.className = "step-btn primary"; create.textContent = "Create Conference";
  create.onclick = createXCConference;
  btnRow.appendChild(back); btnRow.appendChild(create);
  body.appendChild(btnRow);
}

async function createXCConference() {
  const btn = document.querySelector("#wizardBody .step-btn.primary");
  if (btn) { btn.disabled = true; btn.textContent = "Creating..."; }
  const res = await api("POST", "/api/xc/conferences", xcWizardData);
  if (res.id) {
    document.getElementById("wizardModal").style.display = "none";
    showToast(xcWizardData.name + " created! Syncing athletes...", "success");
    await loadXCConferences();
    await openXCConference(res.id);
    // Poll until all background sync jobs for this conference finish, then reload
    xcPollAutoSync();
  } else {
    showToast(res.error || "Error creating conference", "error");
    if (btn) { btn.disabled = false; btn.textContent = "Create Conference"; }
  }
}

async function xcPollAutoSync() {
  if (!xcsim.data) return;
  // Gather job keys for every team in this conference
  const teamIds = [];
  (xcsim.data.leagues || []).forEach(lg => (lg.teams || []).forEach(t => teamIds.push(t.id)));
  if (!teamIds.length) return;

  const timer = setInterval(async () => {
    const statuses = await Promise.all(
      teamIds.map(id => api("GET", "/api/xc/sync/status/xcteam_" + id))
    );
    const anyRunning = statuses.some(s => s.running);
    if (!anyRunning) {
      clearInterval(timer);
      const errors = statuses.filter(s => s.error).map(s => s.error);
      if (errors.length) showToast("Sync errors: " + errors[0], "error");
      else showToast("All teams synced!", "success");
      // Reload conference data so names, logos, and athletes appear
      xcsim.placements = {};
      xcsim.data = await api("GET", "/api/xc/conferences/" + xcsim.conferenceId);
      await loadXCAllPlacements();
      renderXCConferenceView();
    }
  }, 2500);
}

// ===========================
// INIT
// ===========================
const _PAGE_TO_MODE = {
  "Track League Simulator": "leagues",
  "Meet Scraper":           "meet-scraper",
  "College Scraper":        "college-scraper",
  "Clovis Conversions":     "xc-scraper",
  "XC Meet Simulator":      "xc-sim",
  "Credentials":            "credentials",
};

loadLeagues();

(function applyConfig() {
  const defaultPage = document.body.dataset.defaultPage || "Track League Simulator";
  const mode = _PAGE_TO_MODE[defaultPage] || "leagues";
  if (mode !== "leagues") {
    const item = appSwitcherMenu.querySelector(`[data-mode="${mode}"]`);
    if (item) item.click();
  }
})();