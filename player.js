(function () {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const initialDirParam = params.get("dir");
  const initialTrackParam = params.get("track");

  const app = document.getElementById("app");
  const seriesSelect = document.getElementById("series-select");
  const issueSelect = document.getElementById("issue-select");
  const searchInput = document.getElementById("search-input");
  const searchResultsEl = document.getElementById("search-results");

  let index = null; // archives/index.json

  // "Browsing" is just what's shown in the header/track-list - changing it
  // (e.g. via the series/issue dropdowns) never touches the active player.
  let browsingDir = null;
  let browsingTracks = [];

  // The active player: whatever is actually loaded into the <audio> element.
  // Only an explicit action (clicking a track/search result, a deep link,
  // or landing on the default record at boot) changes this.
  let player = null; // { dir, metadata, tracks, currentIndex }

  let dom = null; // persistent DOM refs, set up once by ensureTemplate()

  function titleCase(slug) {
    return String(slug)
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function formatDuration(seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) return "--:--";
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  // Some older releases' metadata.json stores image filenames as "images/foo.jpg"
  // instead of just "foo.jpg" - normalize so we don't build "images/images/foo.jpg".
  function normalizeImagePath(name) {
    return String(name).replace(/^\/?images\//, "");
  }

  function showError(message) {
    app.innerHTML = `<div id="error"></div>`;
    document.getElementById("error").textContent = message;
  }

  async function loadIndex() {
    let res;
    try {
      res = await fetch("archives/index.json", { cache: "no-store" });
    } catch (err) {
      showError(
        `Couldn't reach "archives/index.json".\n\n` +
        `This page fetches files over HTTP, so it needs to be served ` +
        `(not opened directly as a file://). From the repo root, try:\n\n` +
        `  python3 -m http.server 8000\n\n` +
        `...then open http://localhost:8000/player.html`
      );
      throw err;
    }

    if (!res.ok) {
      showError(
        `No archives/index.json found (HTTP ${res.status}).\n\n` +
        `Generate it first by running, from the repo root:\n\n` +
        `  python3 generate_player_index.py\n\n` +
        `...then reload this page.`
      );
      throw new Error(`HTTP ${res.status}`);
    }

    return res.json();
  }

  async function loadRelease(dir) {
    let res;
    try {
      res = await fetch(`${dir}/metadata.json`, { cache: "no-store" });
    } catch (err) {
      showError(
        `Couldn't reach "${dir}/metadata.json".\n\n` +
        `This page fetches files over HTTP, so it needs to be served ` +
        `(not opened directly as a file://). From the repo root, try:\n\n` +
        `  python3 -m http.server 8000\n\n` +
        `...then open http://localhost:8000/player.html?dir=${encodeURIComponent(dir)}`
      );
      throw err;
    }

    if (!res.ok) {
      showError(`No metadata.json found at "${dir}" (HTTP ${res.status}).`);
      throw new Error(`HTTP ${res.status}`);
    }

    return res.json();
  }

  // Links to the static page generate_share_pages.py writes for this track, which
  // carries its Open Graph tags (link previews) and forwards to player.html.
  function buildShareUrl(trackNum) {
    const sharePath = player.dir
      .replace(/^archives\//, "")
      .split("/")
      .map(encodeURIComponent)
      .join("/");
    return new URL(`share/${sharePath}/${encodeURIComponent(trackNum)}.html`, window.location.href).toString();
  }

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (err) {
        // fall through to legacy path
      }
    }
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (err) {
      ok = false;
    }
    document.body.removeChild(textarea);
    return ok;
  }

  // ---- Series / issue dropdowns ----

  function findCollection(name) {
    return (index.collections || []).find((c) => c.name === name) || null;
  }

  function populateSeriesSelect(selectedName) {
    seriesSelect.innerHTML = "";
    (index.collections || []).forEach((collection) => {
      const opt = document.createElement("option");
      opt.value = collection.name;
      opt.textContent = titleCase(collection.name);
      seriesSelect.appendChild(opt);
    });
    if (selectedName) seriesSelect.value = selectedName;
  }

  function populateIssueSelect(collectionName, selectedDir) {
    const collection = findCollection(collectionName);
    const releases = collection ? collection.releases || [] : [];
    issueSelect.innerHTML = "";
    releases.forEach((release) => {
      const opt = document.createElement("option");
      opt.value = release.dir;
      opt.textContent = release.title || titleCase(release.folder);
      issueSelect.appendChild(opt);
    });
    if (selectedDir && releases.some((r) => r.dir === selectedDir)) {
      issueSelect.value = selectedDir;
    } else if (releases.length > 0) {
      // Default to the most recently added release in the series.
      issueSelect.value = releases[releases.length - 1].dir;
    }
    return issueSelect.value;
  }

  function findCollectionForDir(dir) {
    return (index.collections || []).find((c) => (c.releases || []).some((r) => r.dir === dir));
  }

  // Most recently archived release across every series, by added_at
  // (archives/*/*/raw.json mtime - see generate_player_index.py).
  function findMostRecentRelease() {
    let best = null;
    (index.collections || []).forEach((collection) => {
      (collection.releases || []).forEach((release) => {
        if (release.added_at == null) return;
        if (!best || release.added_at > best.release.added_at) {
          best = { collectionName: collection.name, release };
        }
      });
    });
    return best;
  }

  // Navigate to a specific track (from search) - this is an explicit "play
  // this" action, so it always takes over the active player.
  function goToRelease(dir, trackNum) {
    const collection = findCollectionForDir(dir);
    if (collection) {
      populateSeriesSelect(collection.name);
      populateIssueSelect(collection.name, dir);
    }
    browseAndPlay(dir, trackNum, { autoplay: true });
  }

  // ---- Search (title first, then lyrics) ----

  function normalizeText(s) {
    return String(s || "").toLowerCase();
  }

  function searchTracks(query) {
    const q = normalizeText(query).trim();
    if (!q) return [];
    const titleMatches = [];
    const lyricsMatches = [];
    (index.tracks || []).forEach((t) => {
      if (normalizeText(t.title).includes(q)) {
        titleMatches.push(t);
      } else if (normalizeText(t.lyrics).includes(q)) {
        lyricsMatches.push(t);
      }
    });
    return titleMatches.concat(lyricsMatches);
  }

  function buildLyricsSnippet(lyrics, query) {
    const idx = normalizeText(lyrics).indexOf(normalizeText(query));
    if (idx < 0) return "";
    const start = Math.max(0, idx - 30);
    const end = Math.min(lyrics.length, idx + query.length + 30);
    const snippet = lyrics.slice(start, end).replace(/\s+/g, " ").trim();
    return `${start > 0 ? "…" : ""}${snippet}${end < lyrics.length ? "…" : ""}`;
  }

  function renderSearchResults(results, query) {
    searchResultsEl.innerHTML = "";

    if (results.length === 0) {
      const li = document.createElement("li");
      li.className = "search-result";
      li.textContent = "No matches.";
      searchResultsEl.appendChild(li);
      searchResultsEl.hidden = false;
      return;
    }

    results.slice(0, 25).forEach((t) => {
      const releaseLabel = t.release_title || titleCase(t.release_folder);
      const matchedTitle = normalizeText(t.title).includes(normalizeText(query));
      const snippet = !matchedTitle && t.lyrics ? buildLyricsSnippet(t.lyrics, query) : "";

      const li = document.createElement("li");
      li.className = "search-result";
      li.innerHTML = `
        <span class="search-result-title"></span>
        <span class="search-result-release"></span>
        ${snippet ? `<span class="search-result-snippet"></span>` : ""}
      `;
      li.querySelector(".search-result-title").textContent = t.title || "Untitled";
      li.querySelector(".search-result-release").textContent = `${titleCase(t.collection)} — ${releaseLabel}`;
      if (snippet) li.querySelector(".search-result-snippet").textContent = snippet;

      li.addEventListener("click", () => {
        goToRelease(t.dir, t.track_num);
        searchInput.value = "";
        searchResultsEl.hidden = true;
        searchResultsEl.innerHTML = "";
      });

      searchResultsEl.appendChild(li);
    });

    searchResultsEl.hidden = false;
  }

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      const query = searchInput.value;
      if (!index || !query.trim()) {
        searchResultsEl.hidden = true;
        searchResultsEl.innerHTML = "";
        return;
      }
      renderSearchResults(searchTracks(query), query);
    });

    document.addEventListener("click", (e) => {
      if (e.target !== searchInput && !searchResultsEl.contains(e.target)) {
        searchResultsEl.hidden = true;
      }
    });
  }

  // Switching series/issue is pure browsing: if a player is already active,
  // leave it running untouched. Only before anything has ever played do we
  // cue up the browsed release's first track, so there's something to see.
  function browse(dir) {
    if (player) {
      browseOnly(dir);
    } else {
      browseAndPlay(dir, null, { autoplay: false });
    }
  }

  seriesSelect.addEventListener("change", () => {
    const dir = populateIssueSelect(seriesSelect.value, null);
    if (dir) browse(dir);
  });

  issueSelect.addEventListener("change", () => {
    if (issueSelect.value) browse(issueSelect.value);
  });

  // ---- Template / persistent DOM ----

  function ensureTemplate() {
    if (dom) return dom;

    const template = document.getElementById("player-template");
    app.innerHTML = "";
    app.appendChild(template.content.cloneNode(true));

    dom = {
      releaseCollection: document.getElementById("release-collection"),
      releaseTitle: document.getElementById("release-title"),
      releaseImage: document.getElementById("release-image"),
      trackList: document.getElementById("track-list"),
      audio: document.getElementById("audio"),
      nowPlayingEmpty: document.getElementById("now-playing-empty"),
      nowPlayingContent: document.getElementById("now-playing-content"),
      trackImage: document.getElementById("track-image"),
      trackTitle: document.getElementById("track-title"),
      trackCredits: document.getElementById("track-credits"),
      trackDate: document.getElementById("track-date"),
      lyricsWrap: document.getElementById("lyrics-wrap"),
      lyrics: document.getElementById("lyrics"),
      extras: document.getElementById("extras"),
      prevBtn: document.getElementById("prev-btn"),
      nextBtn: document.getElementById("next-btn"),
      shareBtn: document.getElementById("share-btn"),
      shareFeedback: document.getElementById("share-feedback"),
    };

    dom.prevBtn.addEventListener("click", () => {
      if (!player || player.currentIndex <= 0) return;
      playTrack(player.dir, player.metadata, player.tracks, player.currentIndex - 1, { autoplay: true });
    });

    dom.nextBtn.addEventListener("click", () => {
      if (!player || player.currentIndex >= player.tracks.length - 1) return;
      playTrack(player.dir, player.metadata, player.tracks, player.currentIndex + 1, { autoplay: true });
    });

    dom.audio.addEventListener("ended", () => {
      if (!player || player.currentIndex >= player.tracks.length - 1) return;
      playTrack(player.dir, player.metadata, player.tracks, player.currentIndex + 1, { autoplay: true });
    });

    dom.shareBtn.addEventListener("click", async () => {
      if (!player || player.currentIndex < 0) return;
      const track = player.tracks[player.currentIndex];
      const shareUrl = buildShareUrl(track.track_num ?? player.currentIndex + 1);

      if (navigator.share) {
        try {
          await navigator.share({ title: track.title || "Track", url: shareUrl });
          return;
        } catch (err) {
          // User cancelled or share failed - fall back to clipboard.
        }
      }

      const ok = await copyToClipboard(shareUrl);
      dom.shareFeedback.textContent = ok ? "Link copied!" : "Copy failed - select and copy manually.";
      setTimeout(() => { dom.shareFeedback.textContent = ""; }, 2500);
    });

    return dom;
  }

  // Highlight whichever row (if any) matches the active player, within
  // whatever release is currently browsed.
  function highlightActiveRow() {
    dom.trackList.querySelectorAll(".track-row").forEach((row) => {
      const isActive = !!player && player.dir === browsingDir && Number(row.dataset.index) === player.currentIndex;
      row.classList.toggle("active", isActive);
    });
  }

  // ---- Browsing (header + track list only - never touches the player) ----

  function renderBrowsedRelease(metadata, dir) {
    ensureTemplate();
    browsingDir = dir;
    browsingTracks = Array.isArray(metadata.tracks) ? metadata.tracks : [];

    const collection = findCollectionForDir(dir);
    const folder = dir.split("/").filter(Boolean).pop() || "Release";

    dom.releaseCollection.textContent = titleCase(collection ? collection.name : "");
    dom.releaseTitle.textContent = titleCase(folder);

    if (metadata.release_image) {
      dom.releaseImage.src = `${dir}/images/${normalizeImagePath(metadata.release_image)}`;
      dom.releaseImage.hidden = false;
    } else {
      dom.releaseImage.hidden = true;
    }

    dom.trackList.innerHTML = "";
    browsingTracks.forEach((track, i) => {
      const li = document.createElement("li");
      li.className = "track-row";
      li.dataset.index = String(i);
      li.innerHTML = `
        <span class="track-num">${track.track_num ?? i + 1}</span>
        <span class="track-title"></span>
        <span class="track-duration">${formatDuration(track.duration)}</span>
      `;
      li.querySelector(".track-title").textContent = track.title || "Untitled";
      li.addEventListener("click", () => {
        playTrack(dir, metadata, browsingTracks, i, { autoplay: true });
      });
      dom.trackList.appendChild(li);
    });

    highlightActiveRow();
  }

  function browseOnly(dir) {
    loadRelease(dir)
      .then((metadata) => renderBrowsedRelease(metadata, dir))
      .catch((err) => console.error(err));
  }

  // Browse to a release and make it the active player (an explicit "play
  // this" action - a deep link, a search result, or a track click).
  function browseAndPlay(dir, trackNum, opts = {}) {
    loadRelease(dir)
      .then((metadata) => {
        renderBrowsedRelease(metadata, dir);

        if (browsingTracks.length === 0) {
          if (!player) dom.nowPlayingEmpty.textContent = "This release has no tracks yet.";
          return;
        }

        const idx = trackNum != null
          ? browsingTracks.findIndex((t) => String(t.track_num) === String(trackNum))
          : 0;
        playTrack(dir, metadata, browsingTracks, idx >= 0 ? idx : 0, { autoplay: opts.autoplay !== false });
      })
      .catch((err) => console.error(err));
  }

  // ---- The active player ----

  function playTrack(dir, metadata, tracks, idx, opts = {}) {
    const track = tracks[idx];
    if (!track) return;

    player = { dir, metadata, tracks, currentIndex: idx };

    dom.nowPlayingEmpty.hidden = true;
    dom.nowPlayingContent.hidden = false;

    const imageFile = track.track_image || metadata.release_image;
    if (imageFile) {
      dom.trackImage.src = `${dir}/images/${normalizeImagePath(imageFile)}`;
      dom.trackImage.hidden = false;
    } else {
      dom.trackImage.hidden = true;
    }

    dom.trackTitle.textContent = track.title || "Untitled";
    dom.trackCredits.textContent = track.credits || "";
    dom.trackDate.textContent = track.date_written || "";

    if (track.lyrics) {
      dom.lyrics.textContent = track.lyrics;
      dom.lyricsWrap.hidden = false;
    } else {
      dom.lyricsWrap.hidden = true;
    }

    dom.extras.innerHTML = "";
    if (track.reference_video) {
      const wrap = document.createElement("div");
      wrap.className = "extra-video";
      wrap.innerHTML = `
        <div class="extra-label">Reference video</div>
        <video controls preload="none" src="${dir}/${track.reference_video}"></video>
      `;
      dom.extras.appendChild(wrap);
    }
    if (track.reference_link) {
      const wrap = document.createElement("div");
      wrap.className = "extra-link";
      const label = track.reference_link_title || track.reference_link;
      wrap.innerHTML = `
        <div class="extra-label">Reference link</div>
        <a href="${track.reference_link}" target="_blank" rel="noopener noreferrer"></a>
      `;
      wrap.querySelector("a").textContent = label;
      dom.extras.appendChild(wrap);
    }

    if (track.audio_file) {
      dom.audio.src = `${dir}/audio/${track.audio_file}`;
      if (opts.autoplay) {
        dom.audio.play().catch(() => {
          // Autoplay blocked - user can press play manually.
        });
      }
    } else {
      dom.audio.removeAttribute("src");
    }

    const url = new URL(window.location.href);
    url.searchParams.set("dir", dir);
    url.searchParams.set("track", track.track_num ?? idx + 1);
    window.history.replaceState({}, "", url);

    // If we're currently browsing the release that just became active,
    // reflect it in the track list; otherwise leave the browsed list alone.
    if (browsingDir === dir) highlightActiveRow();
  }

  // ---- Boot ----

  loadIndex()
    .then((loadedIndex) => {
      index = loadedIndex;

      let dir = initialDirParam;
      let collectionName = dir ? (findCollectionForDir(dir) || {}).name : null;

      if (!collectionName) {
        // No ?dir= in the URL - default to whatever was archived most
        // recently, regardless of which series it belongs to.
        const mostRecent = findMostRecentRelease();
        if (mostRecent) {
          collectionName = mostRecent.collectionName;
          dir = mostRecent.release.dir;
        } else {
          const first = (index.collections || [])[0];
          collectionName = first ? first.name : null;
          dir = null;
        }
      }

      if (!collectionName) {
        showError("No releases found in archives/index.json yet.");
        return;
      }

      populateSeriesSelect(collectionName);
      const resolvedDir = populateIssueSelect(collectionName, dir);

      if (resolvedDir) {
        // Only autoplay if the URL explicitly asked for a track (a shared
        // deep link); otherwise just cue up the default record quietly.
        browseAndPlay(resolvedDir, initialTrackParam, { autoplay: !!initialTrackParam });
      }
    })
    .catch((err) => console.error(err));
})();
