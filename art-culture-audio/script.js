const HISTORY_KEY = 'audioArchiveHistory';
const STATUS_LABEL = {
    not_started: 'Unheard',
    in_progress: 'In Progress',
    completed: 'Completed',
};

const DATE_FORMATTER = new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric',
});

function formatDate(dateStr) {
    const time = dateStr ? new Date(dateStr).getTime() : NaN;
    return Number.isNaN(time) ? '' : DATE_FORMATTER.format(new Date(time));
}

// Warm, muted, editorial palette — one hue per topic, no cool grays or neons.
const TOPIC_COLORS = {
    History: '#c9a84c',       // gold
    Philosophy: '#a0522d',    // sienna
    Culture: '#c1694f',       // terracotta
    Sociology: '#7d7a3f',     // olive
    Economics: '#8c6a3f',     // bronze
    Arts: '#a3463d',          // brick red
    'Art History': '#b0743a', // ochre
    Literature: '#6b4f3f',    // umber
    Uncategorized: '#8a7f6a', // taupe
};

const PROGRAM_LABELS = {
    reith_lectures: 'Reith Lectures',
    reith_lectures_modern: 'Reith Lectures',
    in_our_time: 'In Our Time',
    in_our_time_history: 'In Our Time',
    in_our_time_main: 'In Our Time',
    the_documentary: 'The Documentary',
    analysis: 'Analysis',
    thinking_allowed: 'Thinking Allowed',
    more_or_less: 'More or Less',
    great_lives: 'Great Lives',
    free_thinking: 'Free Thinking',
    art_of_now: 'Art of Now',
    dlf_kultur_fazit: 'Deutschlandfunk Kultur',
    dlf_kultur_im_gespraech: 'Deutschlandfunk Kultur',
    dlf_kultur_lange_nacht: 'Deutschlandfunk Kultur',
    br2_kulturwelt: 'BR2 Kultur',
    br2_kulturleben: 'BR2 Kultur',
};

function programLabel(episode) {
    return PROGRAM_LABELS[episode.feed] || 'Other';
}

function topicTag(topic) {
    if (!topic || topic === 'Uncategorized') return '';
    const color = TOPIC_COLORS[topic] || TOPIC_COLORS.Uncategorized;
    return `<span class="tag" style="--tag-color: ${color}">${topic}</span>`;
}

const LANG_LABEL = { de: 'Deutsch' };
const LANGUAGE_FILTER_LABEL = { en: 'English', de: 'Deutsch' };

// Episodes carry `lang` only when it is not English.
function episodeLang(episode) {
    return episode.lang || 'en';
}

function langTag(episode) {
    const label = LANG_LABEL[episode.lang];
    return label ? `<span class="tag" style="--tag-color: ${TOPIC_COLORS.Uncategorized}">${label}</span>` : '';
}

function toRoman(n) {
    const table = [[100, 'C'], [90, 'XC'], [50, 'L'], [40, 'XL'], [10, 'X'], [9, 'IX'], [5, 'V'], [4, 'IV'], [1, 'I']];
    let result = '';
    table.forEach(([value, glyph]) => {
        while (n >= value) { result += glyph; n -= value; }
    });
    return result;
}

function artistSlug(name) {
    return name.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

function loadHistory() {
    try {
        return JSON.parse(localStorage.getItem(HISTORY_KEY)) || {};
    } catch {
        return {};
    }
}

function saveHistory(history) {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(history));
}

// Synced across devices via data/completed.json (written by the "Mark Episode
// Completed" GitHub Actions workflow) — takes priority over the purely local,
// per-browser localStorage status.
let sharedCompleted = {};

function getStatus(history, id) {
    if (sharedCompleted[id]) return 'completed';
    return history[id]?.status || 'not_started';
}

function markAccessed(id) {
    const history = loadHistory();
    const now = new Date().toISOString();
    const existing = history[id];
    history[id] = {
        status: existing?.status === 'completed' ? 'completed' : 'in_progress',
        firstAccessed: existing?.firstAccessed || now,
        lastAccessed: now,
        accessCount: (existing?.accessCount || 0) + 1,
    };
    saveHistory(history);
}

function markCompleted(id) {
    const history = loadHistory();
    const now = new Date().toISOString();
    const existing = history[id];
    history[id] = {
        status: 'completed',
        firstAccessed: existing?.firstAccessed || now,
        lastAccessed: now,
        completedAt: now,
        accessCount: existing?.accessCount || 1,
    };
    saveHistory(history);
}

const PAGE_SIZE = 20;

let episodes = [];
let history = loadHistory();
let activeStatusFilter = 'all';
let activeTopicFilter = 'all';
let activeProgramFilter = 'Reith Lectures';
let activeLanguageFilter = 'all';
let activeArtistFilter = 'all'; // 'all' | 'any' (names an artist) | 'german'
let artistsScope = 'all'; // Artists page: 'all' | 'german'
let activeMovement = 'all';
let artistsMeta = {};
let activeTranscriptFilter = 'all';
let activeQuery = '';
let currentPage = 1;

const libraryView = document.getElementById('view-library');
const episodeView = document.getElementById('view-episode');
const historyView = document.getElementById('view-history');
const artistsView = document.getElementById('view-artists');
const artistIndexEl = document.getElementById('artistIndex');
const artistsEmptyStateEl = document.getElementById('artistsEmptyState');
const languageFiltersEl = document.getElementById('languageFilters');
const artistFiltersEl = document.getElementById('artistFilters');
const movementFilterEl = document.getElementById('movementFilter');
const artistScopeEl = document.getElementById('artistScope');
const episodeArtistsEl = document.getElementById('episodeArtists');
const episodeListEl = document.getElementById('episodeList');
const emptyStateEl = document.getElementById('emptyState');
const historyListEl = document.getElementById('historyList');
const historyEmptyStateEl = document.getElementById('historyEmptyState');
const navLinks = document.querySelectorAll('.header__link[data-view]');
const statsEl = document.getElementById('stats');
const searchEl = document.getElementById('search');
const statusFiltersEl = document.getElementById('statusFilters');
const transcriptFiltersEl = document.getElementById('transcriptFilters');
const topicFilterEl = document.getElementById('topicFilter');
const filtersToggleEl = document.getElementById('filtersToggle');
const filtersPanelEl = document.getElementById('filtersPanel');
const movementGroupEl = document.getElementById('movementGroup');
const activeFiltersEl = document.getElementById('activeFilters');
const programFilterEl = document.getElementById('programFilter');
const paginationEl = document.getElementById('pagination');
const backLink = document.getElementById('backToLibrary');
const markCompletedBtn = document.getElementById('markCompleted');
const audioPlayer = document.getElementById('audioPlayer');

function renderTopicFilters() {
    // Counts reflect every other active filter, so they match what each pill would show.
    const matching = filteredEpisodes({ ignoreTopic: true });
    const counts = {};
    matching.forEach((e) => {
        if (!e.topic) return;
        counts[e.topic] = (counts[e.topic] || 0) + 1;
    });
    if (activeTopicFilter !== 'all' && !counts[activeTopicFilter]) counts[activeTopicFilter] = 0;
    const topics = Object.keys(counts).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));

    topicFilterEl.innerHTML = '';
    [['all', `All Topics (${matching.length})`]]
        .concat(topics.map((topic) => [topic, `${topic} (${counts[topic]})`]))
        .forEach(([value, text]) => {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = text;
            option.selected = value === activeTopicFilter;
            topicFilterEl.appendChild(option);
        });
}

function makePill(label, dataAttr, value, active) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `pill ${active ? 'pill--active' : ''}`;
    btn.dataset[dataAttr] = value;
    btn.textContent = label;
    return btn;
}

function renderLanguageFilters() {
    const base = filteredEpisodes({ ignoreLanguage: true });
    const counts = {};
    base.forEach((e) => { counts[episodeLang(e)] = (counts[episodeLang(e)] || 0) + 1; });
    // Offer every language present in the archive, not just those in the current view,
    // so e.g. Deutsch stays reachable while the default programme is English-only.
    const present = new Set(episodes.map(episodeLang));

    languageFiltersEl.innerHTML = '';
    languageFiltersEl.appendChild(makePill(`All (${base.length})`, 'language', 'all', activeLanguageFilter === 'all'));
    Object.keys(LANGUAGE_FILTER_LABEL).filter(code => present.has(code)).forEach((code) => {
        languageFiltersEl.appendChild(
            makePill(`${LANGUAGE_FILTER_LABEL[code]} (${counts[code] || 0})`, 'language', code, activeLanguageFilter === code)
        );
    });
}

function isGermanArtist(name) {
    return !!artistsMeta[name]?.link;
}

// Artists that count for the active filter: all named artists, or German ones only.
function artistsForFilter(episode) {
    const names = episode.artists || [];
    return activeArtistFilter === 'german' ? names.filter(isGermanArtist) : names;
}

const ARTIST_FILTER_LABEL = { any: 'Naming an artist', german: 'German artists' };

function renderArtistFilters() {
    const base = filteredEpisodes({ ignoreArtist: true });
    const anyCount = base.filter(e => (e.artists || []).length > 0).length;
    const germanCount = base.filter(e => (e.artists || []).some(isGermanArtist)).length;

    artistFiltersEl.innerHTML = '';
    [['all', `All (${base.length})`], ['any', `${ARTIST_FILTER_LABEL.any} (${anyCount})`], ['german', `${ARTIST_FILTER_LABEL.german} (${germanCount})`]]
        .forEach(([value, label]) => {
            artistFiltersEl.appendChild(makePill(label, 'artist', value, activeArtistFilter === value));
        });

    movementGroupEl.hidden = activeArtistFilter === 'all';
    movementFilterEl.innerHTML = '';
    if (activeArtistFilter === 'all') return;

    const scoped = filteredEpisodes({ ignoreMovement: true }).filter(e => artistsForFilter(e).length > 0);
    const counts = {};
    scoped.forEach(e => {
        new Set(artistsForFilter(e).map(n => artistsMeta[n]?.movement).filter(Boolean))
            .forEach(m => { counts[m] = (counts[m] || 0) + 1; });
    });
    if (activeMovement !== 'all' && !counts[activeMovement]) counts[activeMovement] = 0;
    // Biggest movements first; the catch-all "Other" last.
    const movements = Object.keys(counts).sort((a, b) =>
        (a === 'Other') - (b === 'Other') || counts[b] - counts[a] || a.localeCompare(b));

    [['all', `All Movements (${scoped.length})`]]
        .concat(movements.map(m => [m, `${m} (${counts[m]})`]))
        .forEach(([value, text]) => {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = text;
            option.selected = value === activeMovement;
            movementFilterEl.appendChild(option);
        });
}

const TRANSCRIPT_FILTER_LABEL = { yes: 'Transcribed', no: 'Not yet transcribed' };

// Chips (and the Filters button's count) cover the filters that live in the
// panel plus Topic; Programme and search are always visible in the bar itself.
function activeFilterChips() {
    const chips = [];
    if (activeTopicFilter !== 'all') {
        chips.push({ label: `Topic: ${activeTopicFilter}`, clear: () => { activeTopicFilter = 'all'; } });
    }
    if (activeStatusFilter !== 'all') {
        chips.push({
            label: `Status: ${STATUS_LABEL[activeStatusFilter]}`,
            clear: () => { activeStatusFilter = 'all'; activatePill(statusFiltersEl, 'status', 'all'); },
        });
    }
    if (activeTranscriptFilter !== 'all') {
        chips.push({
            label: `Transcript: ${TRANSCRIPT_FILTER_LABEL[activeTranscriptFilter]}`,
            clear: () => { activeTranscriptFilter = 'all'; activatePill(transcriptFiltersEl, 'transcript', 'all'); },
        });
    }
    if (activeLanguageFilter !== 'all') {
        chips.push({
            label: `Language: ${LANGUAGE_FILTER_LABEL[activeLanguageFilter]}`,
            clear: () => { activeLanguageFilter = 'all'; },
        });
    }
    if (activeArtistFilter !== 'all') {
        chips.push({ label: `Artists: ${ARTIST_FILTER_LABEL[activeArtistFilter]}`, clear: () => { activeArtistFilter = 'all'; activeMovement = 'all'; } });
        if (activeMovement !== 'all') {
            chips.push({ label: `Movement: ${activeMovement}`, clear: () => { activeMovement = 'all'; } });
        }
    }
    return chips;
}

function renderActiveFilters() {
    const chips = activeFilterChips();
    activeFiltersEl.hidden = chips.length === 0;
    activeFiltersEl.innerHTML = '';

    chips.forEach((chip) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'active-filters__chip';
        btn.textContent = `${chip.label} ×`;
        btn.setAttribute('aria-label', `Remove filter ${chip.label}`);
        btn.addEventListener('click', () => {
            chip.clear();
            currentPage = 1;
            renderStats();
            renderList();
        });
        activeFiltersEl.appendChild(btn);
    });

    if (chips.length > 1) {
        const clearAll = document.createElement('button');
        clearAll.type = 'button';
        clearAll.className = 'active-filters__clear';
        clearAll.textContent = 'Clear all';
        clearAll.addEventListener('click', () => {
            chips.forEach(chip => chip.clear());
            currentPage = 1;
            renderStats();
            renderList();
        });
        activeFiltersEl.appendChild(clearAll);
    }

    // Count only what is tucked away in the panel (Topic is already visible in the bar).
    const hidden = chips.filter(chip => !chip.label.startsWith('Topic:')).length;
    filtersToggleEl.textContent = hidden ? `Filters · ${hidden}` : 'Filters';
}

function renderProgramFilter() {
    const counts = {};
    episodes.forEach((e) => {
        const label = programLabel(e);
        counts[label] = (counts[label] || 0) + 1;
    });
    const programs = Object.keys(counts).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));

    programFilterEl.innerHTML = '';
    [['all', `All Programmes (${episodes.length})`]]
        .concat(programs.map((label) => [label, `${label} (${counts[label]})`]))
        .forEach(([value, text]) => {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = text;
            option.selected = value === activeProgramFilter;
            programFilterEl.appendChild(option);
        });
}

function renderStats() {
    const total = episodes.length;
    const transcribed = episodes.filter(e => e.has_transcript).length;
    const completed = episodes.filter(e => getStatus(history, e.id) === 'completed').length;

    statsEl.innerHTML = `
        <button type="button" class="stat ${activeStatusFilter === 'all' && activeTranscriptFilter === 'all' ? 'stat--active' : ''}" data-stat="total">
            <span class="stat__value">${total}</span><span class="stat__label">Episodes</span>
        </button>
        <button type="button" class="stat ${activeTranscriptFilter === 'yes' ? 'stat--active' : ''}" data-stat="transcribed">
            <span class="stat__value">${transcribed}</span><span class="stat__label">Transcribed</span>
        </button>
        <button type="button" class="stat ${activeStatusFilter === 'completed' ? 'stat--active' : ''}" data-stat="completed">
            <span class="stat__value">${completed}</span><span class="stat__label">Completed</span>
        </button>
    `;
}

function activatePill(container, dataAttr, value) {
    [...container.children].forEach((c) => {
        c.classList.toggle('pill--active', c.dataset[dataAttr] === value);
    });
}


function filteredEpisodes({ ignoreTopic = false, ignoreMovement = false, ignoreLanguage = false, ignoreArtist = false } = {}) {
    return episodes.filter(e => {
        const matchesLanguage = ignoreLanguage || activeLanguageFilter === 'all' || episodeLang(e) === activeLanguageFilter;
        const matchesArtist = ignoreArtist || activeArtistFilter === 'all' || artistsForFilter(e).length > 0;
        const matchesMovement = ignoreMovement || ignoreArtist || activeArtistFilter === 'all' || activeMovement === 'all'
            || artistsForFilter(e).some(name => artistsMeta[name]?.movement === activeMovement);
        const status = getStatus(history, e.id);
        const matchesStatus = activeStatusFilter === 'all' || status === activeStatusFilter;
        const matchesTopic = ignoreTopic || activeTopicFilter === 'all' || e.topic === activeTopicFilter;
        const matchesProgram = activeProgramFilter === 'all' || programLabel(e) === activeProgramFilter;
        const matchesTranscript = activeTranscriptFilter === 'all'
            || (activeTranscriptFilter === 'yes' ? !!e.has_transcript : !e.has_transcript);
        const matchesQuery = e.title.toLowerCase().includes(activeQuery.toLowerCase());
        return matchesStatus && matchesTopic && matchesProgram && matchesTranscript && matchesQuery
            && matchesArtist && matchesMovement && matchesLanguage;
    });
}

function renderList() {
    renderTopicFilters();
    renderLanguageFilters();
    renderArtistFilters();
    renderActiveFilters();
    const list = filteredEpisodes();
    const pageCount = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    currentPage = Math.min(Math.max(1, currentPage), pageCount);
    const start = (currentPage - 1) * PAGE_SIZE;
    const pageItems = list.slice(start, start + PAGE_SIZE);

    episodeListEl.innerHTML = '';
    emptyStateEl.hidden = list.length > 0;

    pageItems.forEach((episode) => {
        const status = getStatus(history, episode.id);
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 'episode-card';
        card.innerHTML = `
            <span class="episode-card__heading">
                <span class="episode-card__title">${episode.title}</span>
                ${langTag(episode)}${topicTag(episode.topic)}
            </span>
            <span class="episode-card__meta">
                <span class="status-badge status-badge--${status}">${STATUS_LABEL[status]}</span>
                ${formatDate(episode.published) ? `<span class="episode-card__published">${formatDate(episode.published)}</span>` : ''}
            </span>
        `;
        card.addEventListener('click', () => {
            location.hash = `#/episode/${episode.id}`;
        });
        episodeListEl.appendChild(card);
    });

    renderPagination(pageCount);
}

function renderPagination(pageCount) {
    paginationEl.innerHTML = '';
    if (pageCount <= 1) return;

    const makeBtn = (label, page, disabled = false) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'pill';
        btn.textContent = label;
        if (disabled) btn.disabled = true;
        else btn.addEventListener('click', () => {
            currentPage = page;
            renderList();
        });
        return btn;
    };

    paginationEl.appendChild(makeBtn('Prev', currentPage - 1, currentPage === 1));

    const pageLabel = document.createElement('span');
    pageLabel.className = 'pill pill--active pagination__page';
    pageLabel.textContent = `${currentPage} / ${pageCount}`;
    paginationEl.appendChild(pageLabel);

    paginationEl.appendChild(makeBtn('Next', currentPage + 1, currentPage === pageCount));
}

function renderEpisodeNav(episode) {
    const navEls = document.querySelectorAll('.episode-nav');
    const ordered = episodes
        .filter(e => programLabel(e) === programLabel(episode))
        .sort((a, b) => parsePublished(a.published) - parsePublished(b.published));
    const index = ordered.findIndex(e => e.id === episode.id);
    navEls.forEach(navEl => { navEl.hidden = index === -1; });
    if (index === -1) return;

    const targets = { prev: ordered[index - 1], next: ordered[index + 1] };
    const labels = { prev: 'Previous', next: 'Next' };
    document.querySelectorAll('.episode-nav__link').forEach(link => {
        const dir = link.dataset.dir;
        const target = targets[dir];
        link.hidden = !target;
        if (!target) return;
        link.href = `#/episode/${target.id}`;
        link.innerHTML = '';
        const labelEl = document.createElement('span');
        labelEl.className = 'episode-nav__label';
        labelEl.textContent = labels[dir];
        const titleEl = document.createElement('span');
        titleEl.className = 'episode-nav__title';
        titleEl.textContent = target.title;
        link.append(labelEl, titleEl);
    });
}

const transcriptCache = new Map();
let transcriptRequestId = null;

// Transcripts live in separate files (not in episodes.json) and are fetched
// only when an episode is opened.
function loadTranscript(episode) {
    const transcriptBody = document.getElementById('transcriptBody');
    transcriptRequestId = episode.id;

    const show = (text, isEmpty) => {
        if (transcriptRequestId !== episode.id) return; // user navigated away
        transcriptBody.textContent = text;
        transcriptBody.lang = episode.lang || 'en';
        transcriptBody.classList.toggle('transcript--empty', isEmpty);
    };

    if (!episode.transcript_file) {
        show('No transcript has been generated for this episode yet.', true);
        return;
    }
    if (transcriptCache.has(episode.id)) {
        show(transcriptCache.get(episode.id), false);
        return;
    }

    show('Loading transcript…', true);
    fetch(encodeURI(episode.transcript_file))
        .then(res => {
            if (!res.ok) throw new Error(res.status);
            return res.text();
        })
        .then(text => {
            transcriptCache.set(episode.id, text);
            show(text, false);
        })
        .catch(() => show('Could not load the transcript. Please try again.', true));
}

function renderEpisode(id) {
    const episode = episodes.find(e => e.id === id);
    if (!episode) {
        location.hash = '#/';
        return;
    }

    document.getElementById('episodeEyebrow').textContent =
        `II. ${episode.has_transcript ? 'Lecture with Transcript' : 'Audio Recording'}`;
    document.getElementById('episodeTitle').textContent = episode.title;
    document.getElementById('episodePublished').textContent = formatDate(episode.published);

    audioPlayer.src = episode.mp3;

    loadTranscript(episode);

    renderEpisodeArtists(episode);

    renderEpisodeNav(episode);

    updateStatusBadge(episode.id);

    markCompletedBtn.onclick = () => {
        markCompleted(episode.id);
        history = loadHistory();
        updateStatusBadge(episode.id);
    };

    const copyTitleBtn = document.getElementById('copyTitle');
    copyTitleBtn.onclick = () => {
        navigator.clipboard?.writeText(episode.title);
        const original = copyTitleBtn.textContent;
        copyTitleBtn.textContent = 'Copied!';
        setTimeout(() => { copyTitleBtn.textContent = original; }, 1500);
    };

    audioPlayer.onplay = () => {
        markAccessed(episode.id);
        history = loadHistory();
        updateStatusBadge(episode.id);
    };
}

function renderEpisodeArtists(episode) {
    const names = (episode.artists || []).filter(n => artistsMeta[n]);
    episodeArtistsEl.hidden = names.length === 0;
    episodeArtistsEl.querySelectorAll('.artist-chip').forEach(el => el.remove());
    names.forEach(name => {
        const chip = document.createElement('a');
        chip.className = 'artist-chip';
        chip.href = `#/artists/${artistSlug(name)}`;
        chip.textContent = name;
        episodeArtistsEl.appendChild(chip);
    });
}

const LINK_LABEL = { born: 'Born in Germany', worked: 'Worked in Germany' };

// First four-digit year in "1881–1973" / "b. 1937" / "c. 1470–1528"; unknown sorts last.
function birthYear(meta) {
    const match = (meta.years || '').match(/\d{4}/);
    return match ? Number(match[0]) : Infinity;
}

function renderArtistScope() {
    const names = Object.keys(artistsMeta);
    const germanCount = names.filter(isGermanArtist).length;
    artistScopeEl.innerHTML = '';
    [['all', `All Artists (${names.length})`], ['german', `German Artists (${germanCount})`]].forEach(([value, label]) => {
        artistScopeEl.appendChild(makePill(label, 'scope', value, artistsScope === value));
    });
}

function renderArtists(targetSlug) {
    renderArtistScope();
    const names = Object.keys(artistsMeta).filter(n => artistsScope === 'all' || isGermanArtist(n));
    artistIndexEl.innerHTML = '';
    artistsEmptyStateEl.hidden = names.length > 0;

    // Movements in the order their earliest-born artist appears; "Other" last.
    const earliest = {};
    names.forEach(n => {
        const m = artistsMeta[n].movement;
        earliest[m] = Math.min(earliest[m] ?? Infinity, birthYear(artistsMeta[n]));
    });
    const movements = Object.keys(earliest).sort((a, b) =>
        (a === 'Other') - (b === 'Other') || earliest[a] - earliest[b] || a.localeCompare(b));

    const episodeCount = (name) => episodes.filter(e => (e.artists || []).includes(name)).length;

    movements.forEach((movement, index) => {
        const group = document.createElement('section');
        group.className = 'artist-group';

        const members = names.filter(n => artistsMeta[n].movement === movement);
        const title = document.createElement('h2');
        title.className = 'artist-group__title';
        const numeral = document.createElement('span');
        numeral.className = 'artist-group__numeral';
        numeral.textContent = `${toRoman(index + 1)}.`;
        const count = document.createElement('span');
        count.className = 'artist-group__count';
        count.textContent = ` (${members.length})`;
        title.append(numeral, movement, count);
        group.appendChild(title);

        // Most-discussed first within a movement.
        members.sort((a, b) => episodeCount(b) - episodeCount(a) || a.localeCompare(b)).forEach(name => {
            const meta = artistsMeta[name];
            const slug = artistSlug(name);
            const entry = document.createElement('article');
            entry.className = `artist-entry ${slug === targetSlug ? 'artist-entry--target' : ''}`;
            entry.id = `artist-${slug}`;

            const nameEl = document.createElement('h3');
            nameEl.className = 'artist-entry__name';
            nameEl.textContent = name;

            const metaEl = document.createElement('p');
            metaEl.className = 'artist-entry__meta';
            metaEl.textContent = [meta.years, LINK_LABEL[meta.link] || meta.country].filter(Boolean).join(' · ');

            const list = document.createElement('ul');
            list.className = 'artist-entry__episodes';
            episodes.filter(e => (e.artists || []).includes(name)).forEach(e => {
                const item = document.createElement('li');
                const link = document.createElement('a');
                link.className = 'artist-entry__link';
                link.href = `#/episode/${e.id}`;
                link.textContent = e.lang === 'de' ? `${e.title} (Deutsch)` : e.title;
                item.appendChild(link);
                list.appendChild(item);
            });

            entry.append(nameEl, metaEl, list);
            group.appendChild(entry);
        });

        artistIndexEl.appendChild(group);
    });

    if (targetSlug) {
        const target = document.getElementById(`artist-${targetSlug}`);
        if (target) target.scrollIntoView({ block: 'start' });
    }
}

function renderHistoryList() {
    const ids = new Set([...Object.keys(history), ...Object.keys(sharedCompleted)]);

    const entries = [...ids]
        .map((id) => {
            const episode = episodes.find(e => e.id === id);
            const local = history[id];
            const shared = sharedCompleted[id];
            const lastAccessed = shared?.completed_at || local?.lastAccessed;
            return episode ? { episode, status: getStatus(history, id), lastAccessed } : null;
        })
        .filter(Boolean)
        .sort((a, b) => new Date(b.lastAccessed) - new Date(a.lastAccessed));

    historyListEl.innerHTML = '';
    historyEmptyStateEl.hidden = entries.length > 0;

    entries.forEach(({ episode, status, lastAccessed }) => {
        const card = document.createElement('button');
        card.type = 'button';
        card.className = 'episode-card';
        card.innerHTML = `
            <span class="episode-card__heading">
                <span class="episode-card__title">${episode.title}</span>
                ${langTag(episode)}${topicTag(episode.topic)}
            </span>
            <span class="episode-card__meta">
                <span class="status-badge status-badge--${status}">${STATUS_LABEL[status]}</span>
                <span class="episode-card__published">Last played ${formatDate(lastAccessed)}</span>
            </span>
        `;
        card.addEventListener('click', () => {
            location.hash = `#/episode/${episode.id}`;
        });
        historyListEl.appendChild(card);
    });
}

function setActiveNav(view) {
    navLinks.forEach(link => link.classList.toggle('header__link--active', link.dataset.view === view));
}

function updateStatusBadge(id) {
    const status = getStatus(history, id);
    const badge = document.getElementById('episodeStatus');
    badge.className = `status-badge status-badge--${status}`;
    badge.textContent = STATUS_LABEL[status];
}

function router() {
    const hash = location.hash;
    const episodeMatch = hash.match(/^#\/episode\/(.+)$/);
    const artistsMatch = hash.match(/^#\/artists(?:\/(.+))?$/);

    libraryView.hidden = true;
    historyView.hidden = true;
    artistsView.hidden = true;
    episodeView.hidden = true;
    audioPlayer.pause();

    if (episodeMatch) {
        episodeView.hidden = false;
        setActiveNav('library');
        renderEpisode(episodeMatch[1]);
        window.scrollTo(0, 0);
    } else if (artistsMatch) {
        artistsView.hidden = false;
        setActiveNav('artists');
        renderArtists(artistsMatch[1]);
        if (!artistsMatch[1]) window.scrollTo(0, 0);
    } else if (hash === '#/history') {
        historyView.hidden = false;
        setActiveNav('history');
        history = loadHistory();
        renderHistoryList();
    } else {
        libraryView.hidden = false;
        setActiveNav('library');
        renderStats();
        renderProgramFilter();
        renderList();
    }
}

navLinks.forEach((link) => {
    link.addEventListener('click', () => {
        const routes = { history: '#/history', artists: '#/artists' };
        location.hash = routes[link.dataset.view] || '#/';
    });
});

statsEl.addEventListener('click', (e) => {
    const stat = e.target.closest('.stat');
    if (!stat) return;

    if (stat.dataset.stat === 'transcribed') {
        activeTranscriptFilter = 'yes';
        activeTopicFilter = 'all';
        activatePill(transcriptFiltersEl, 'transcript', 'yes');
    } else if (stat.dataset.stat === 'completed') {
        activeStatusFilter = 'completed';
        activatePill(statusFiltersEl, 'status', 'completed');
    } else {
        activeStatusFilter = 'all';
        activeTranscriptFilter = 'all';
        activeTopicFilter = 'all';
        activeProgramFilter = 'all';
        activeArtistFilter = 'all';
        activeMovement = 'all';
        activeLanguageFilter = 'all';
        activatePill(statusFiltersEl, 'status', 'all');
        activatePill(transcriptFiltersEl, 'transcript', 'all');
    }

    currentPage = 1;
    renderStats();
    renderProgramFilter();
    renderList();
});

searchEl.addEventListener('input', (e) => {
    activeQuery = e.target.value;
    currentPage = 1;
    renderList();
});

statusFiltersEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (!btn) return;
    activeStatusFilter = btn.dataset.status;
    activatePill(statusFiltersEl, 'status', activeStatusFilter);
    currentPage = 1;
    renderStats();
    renderList();
});

transcriptFiltersEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (!btn) return;
    activeTranscriptFilter = btn.dataset.transcript;
    activatePill(transcriptFiltersEl, 'transcript', activeTranscriptFilter);
    // Search across all topics rather than whatever topic happened to be active.
    activeTopicFilter = 'all';
    currentPage = 1;
    renderStats();
    renderList();
});

topicFilterEl.addEventListener('change', (e) => {
    activeTopicFilter = e.target.value;
    currentPage = 1;
    renderList();
});

filtersToggleEl.addEventListener('click', () => {
    filtersPanelEl.hidden = !filtersPanelEl.hidden;
    filtersToggleEl.setAttribute('aria-expanded', String(!filtersPanelEl.hidden));
});

languageFiltersEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (!btn) return;
    activeLanguageFilter = btn.dataset.language;
    if (activeLanguageFilter !== 'all') {
        // Languages cut across programmes, so widen the default programme.
        activeProgramFilter = 'all';
        renderProgramFilter();
    }
    currentPage = 1;
    renderStats();
    renderList();
});

artistFiltersEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (!btn) return;
    activeArtistFilter = btn.dataset.artist;
    activeMovement = 'all';
    if (activeArtistFilter !== 'all') {
        // Artist episodes are spread across programmes and topics, so widen
        // both rather than leaving the default programme in place.
        activeProgramFilter = 'all';
        activeTopicFilter = 'all';
        renderProgramFilter();
    }
    currentPage = 1;
    renderList();
});

movementFilterEl.addEventListener('change', (e) => {
    activeMovement = e.target.value;
    currentPage = 1;
    renderList();
});

artistScopeEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.pill');
    if (!btn) return;
    artistsScope = btn.dataset.scope;
    renderArtists();
});

programFilterEl.addEventListener('change', (e) => {
    activeProgramFilter = e.target.value;
    currentPage = 1;
    renderList();
});

backLink.addEventListener('click', () => {
    location.hash = '#/';
});

window.addEventListener('hashchange', router);

function parsePublished(dateStr) {
    const time = dateStr ? new Date(dateStr).getTime() : NaN;
    return Number.isNaN(time) ? -Infinity : time;
}

Promise.all([
    // Default caching: the host sends an ETag, so repeat visits revalidate (304)
    // instead of re-downloading the whole index.
    fetch('data/episodes.json').then(res => res.json()),
    fetch('data/completed.json', { cache: 'no-store' }).then(res => res.ok ? res.json() : {}).catch(() => ({})),
])
    .then(([data, completedData]) => {
        episodes = (data.episodes || []).sort(
            (a, b) => parsePublished(b.published) - parsePublished(a.published)
        );
        artistsMeta = data.artists || {};
        sharedCompleted = completedData || {};
        router();
    })
    .catch(() => {
        episodeListEl.innerHTML = '<p class="empty-state">Could not load episodes. Run scripts/build_episodes_json.py first.</p>';
    });
