import os, re, json, time, uuid, threading, sqlite3, hashlib, io, random
from flask import Flask, request, jsonify, send_file, Response, abort, stream_with_context
import requests, yt_dlp

app = Flask(__name__)
DB = os.environ.get("SCPLAYER_DB", "/app/library.db")
CACHE = "/app/cache"
os.makedirs(CACHE, exist_ok=True)
_local = threading.local()

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>SCPlayer</title>
<link rel="manifest" href="/manifest.json">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{
  --bg:#000000; --sidebar:#1c1c1e; --player-bg:rgba(28,28,30,0.95);
  --line:#2c2c2e; --fg:#ffffff; --dim:#8e8e93; --acc:#fa2d48; --hover:#2c2c2e;
  --safe-top: env(safe-area-inset-top, 0px);
  --safe-bottom: env(safe-area-inset-bottom, 0px);
}
svg { pointer-events: none; }
button, .nav-item, .track { touch-action: manipulation; }
body{
  background:var(--bg);color:var(--fg);font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  height:100dvh;display:flex;overflow:hidden;
}
#sidebar{
  width:260px;background:var(--sidebar);border-right:1px solid var(--line);
  display:flex;flex-direction:column;flex-shrink:0;transition:transform 0.3s ease;
  z-index:1000;
}
.sidebar-header{padding:24px 20px;display:flex;justify-content:space-between;align-items:center;}
.logo{font-size:22px;font-weight:700;color:var(--fg);letter-spacing:-0.5px;display:flex;align-items:center;gap:8px;}
.logo svg{fill:var(--acc);width:24px;height:24px;}
#close-sidebar{display:none;background:none;border:none;color:var(--dim);font-size:24px;cursor:pointer;padding:10px;}

.nav{padding:0 12px;overflow-y:auto;flex:1;}
.nav-title{font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:var(--dim);margin:24px 12px 8px;font-weight:600;}
.nav-item{
  padding:12px;border-radius:8px;cursor:pointer;color:var(--fg);
  display:flex;align-items:center;gap:10px;margin-bottom:2px;font-weight:500;
}
.nav-item:hover{background:var(--hover);}
.nav-item.active{color:var(--acc);}
.nav-item.active svg{fill:var(--acc);}
.nav-item svg{fill:var(--dim);width:18px;height:18px;}

#main{flex:1;display:flex;flex-direction:column;overflow:hidden;background:var(--bg);}
#header{
  padding:16px 24px;display:flex;align-items:center;gap:16px;
  background:rgba(0,0,0,0.8);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);z-index:20;
  border-bottom:1px solid var(--line);
}
#hamburger{
  display:none;background:none;border:none;color:var(--fg);cursor:pointer;padding:10px;
}
#hamburger svg{width:28px;height:28px;fill:currentColor;}

.search-wrapper{flex:1;position:relative;max-width:600px;}
.search-wrapper svg{position:absolute;left:12px;top:50%;transform:translateY(-50%);fill:var(--dim);width:16px;height:16px;}
#search{width:100%;padding:12px 12px 12px 36px;background:#1c1c1e;color:var(--fg);border:none;border-radius:8px;font-size:16px;outline:none;}
#search:focus{background:#2c2c2e;box-shadow:0 0 0 2px rgba(250,45,72,0.3);}
#shuffle-btn{background:#1c1c1e;color:var(--fg);border:none;padding:12px 16px;border-radius:8px;font-size:14px;font-weight:600;cursor:pointer;display:flex;align-items:center;gap:6px;}
#shuffle-btn.active{color:var(--acc);}

#content{flex:1;overflow-y:auto;padding:24px;padding-bottom:200px;-webkit-overflow-scrolling:touch;}
.track-list{display:flex;flex-direction:column;width:100%;}
.track-header{
  display:grid;grid-template-columns:40px 1fr 120px;gap:16px;
  padding:0 16px 8px;border-bottom:1px solid var(--line);
  font-size:12px;color:var(--dim);font-weight:600;text-transform:uppercase;
}
.track{
  display:grid;grid-template-columns:40px 1fr 120px;gap:16px;align-items:center;
  padding:12px 16px;border-radius:8px;cursor:pointer;transition:background 0.15s;
}
.track:hover{background:var(--hover);}
.track.playing .track-title{color:var(--acc);}
.track.playing .track-idx{color:var(--acc);}
.track-idx{color:var(--dim);text-align:right;font-size:14px;}
.track-info{overflow:hidden;}
.track-title{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:15px;}
.track-artist{color:var(--dim);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;}
.track-actions{display:flex;justify-content:flex-end;gap:12px;opacity:0;transition:opacity 0.2s;}
.track:hover .track-actions{opacity:1;}
.icon-btn{background:none;border:none;color:var(--dim);cursor:pointer;padding:10px;}
.icon-btn svg{fill:currentColor;width:20px;height:20px;}

#player{
  position:fixed;bottom:0;left:0;right:0;z-index:100;
  background:var(--player-bg);backdrop-filter:blur(30px);-webkit-backdrop-filter:blur(30px);
  border-top:1px solid var(--line);padding:12px 24px;
  padding-bottom:calc(12px + var(--safe-bottom));
  display:flex;justify-content:center;
}
.player-inner{width:100%;max-width:800px;display:flex;flex-direction:column;gap:10px;}
.controls{display:flex;justify-content:center;align-items:center;gap:24px;}
.control-btn{background:none;border:none;color:var(--fg);cursor:pointer;display:flex;align-items:center;justify-content:center;padding:10px;}
.control-btn:hover{color:var(--acc);}
.control-btn.active{color:var(--acc);}
.control-btn svg{width:28px;height:28px;fill:currentColor;}
.control-btn.play-btn svg{width:36px;height:36px;}

#modal{position:fixed;inset:0;background:rgba(0,0,0,0.6);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);display:none;align-items:center;justify-content:center;z-index:200;padding:20px;}
.modal-content{background:#1c1c1e;border-radius:16px;padding:24px;width:100%;max-width:400px;}
.modal-content h3{margin-bottom:16px;font-size:20px;font-weight:600;}
.input-group{margin-bottom:16px;}
.input-group label{display:block;font-size:13px;color:var(--dim);margin-bottom:6px;}
.input-group input{width:100%;padding:12px;background:#000;color:var(--fg);border:1px solid var(--line);border-radius:8px;font-size:16px;outline:none;}
.input-group input:focus{border-color:var(--acc);}
.modal-actions{display:flex;gap:12px;justify-content:flex-end;margin-top:24px;}
.btn{background:var(--acc);color:#fff;border:none;padding:12px 24px;border-radius:8px;font-size:16px;font-weight:600;cursor:pointer;}
.btn-ghost{background:none;border:none;color:var(--fg);padding:12px 24px;font-size:16px;font-weight:600;cursor:pointer;}
.empty{padding:60px;text-align:center;color:var(--dim);font-size:15px;}
#loading{display:none;position:fixed;top:20%;left:50%;transform:translateX(-50%);background:var(--acc);color:white;padding:8px 16px;border-radius:20px;font-size:14px;font-weight:600;z-index:999;}

@media (max-width: 768px) {
  #sidebar {
    position: fixed;top: 0;left: 0;bottom: 0;transform: translateX(-100%);
    box-shadow: 5px 0 30px rgba(0,0,0,0.8);pointer-events: none; 
    padding-top: var(--safe-top);
  }
  #sidebar.open { transform: translateX(0); pointer-events: auto; }
  #close-sidebar, #hamburger { display: block; }
  #header { padding: 10px 16px; padding-top: calc(10px + var(--safe-top)); gap: 12px; }
  #shuffle-btn span { display: none; }
  #content { padding: 16px; padding-bottom: 160px; }
  .track-header { display: none; }
  .track { grid-template-columns: 30px 1fr; padding: 14px 8px; }
  .track-actions { display: none; }
  #player { padding: 16px; padding-bottom: calc(16px + var(--safe-bottom)); }
  .controls { gap: 32px; }
}
</style>
</head>
<body>
<div id="loading">Загрузка...</div>
<div id="sidebar">
  <div class="sidebar-header">
    <div class="logo">
      <svg viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-2 14.5v-9l6 4.5-6 4.5z"/></svg>
      SCPlayer
    </div>
    <button id="close-sidebar" onclick="toggleSidebar()">✕</button>
  </div>
  <div class="nav" id="nav">
    <div class="nav-item active" data-view="likes" onclick="loadLikes(); closeMobileSidebar()">
      <svg viewBox="0 0 24 24"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
      Мои лайки
    </div>
    
    <div class="nav-item" data-view="wave" onclick="loadWave(); closeMobileSidebar()" style="color:var(--acc)">
      <svg viewBox="0 0 24 24"><path d="M2 12h20v2H2zM2 8h20v2H2zM2 16h20v2H2z"/></svg>
      Моя волна
    </div>

    <div class="nav-title">Плейлисты</div>
    <div id="playlists"></div>
    <div class="nav-item" onclick="createPlaylist()">
      <svg viewBox="0 0 24 24"><path d="M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z"/></svg>
      Создать плейлист
    </div>
    <div class="nav-title">Настройки</div>
    <div class="nav-item" onclick="importModal()">
      <svg viewBox="0 0 24 24"><path d="M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z"/></svg>
      Импорт лайков
    </div>
  </div>
</div>

<div id="main">
  <div id="header">
    <button id="hamburger" onclick="toggleSidebar()">
      <svg viewBox="0 0 24 24"><path d="M3 18h18v-2H3v2zm0-5h18v-2H3v2zm0-7v2h18V6H3z"/></svg>
    </button>
    <div class="search-wrapper">
      <svg viewBox="0 0 24 24"><path d="M15.5 14h-.79l-.28-.27C15.41 12.59 16 11.11 16 9.5 16 5.91 13.09 3 9.5 3S3 5.91 3 9.5 5.91 16 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>
      <input id="search" placeholder="Поиск..." autocomplete="off">
    </div>
    <button id="shuffle-btn" onclick="toggleShuffle()">
      <svg viewBox="0 0 24 24" style="width:18px;height:18px;fill:currentColor"><path d="M10.59 9.17L5.41 4 4 5.41l5.17 5.17 1.42-1.41zM14.5 4l2.04 2.04L4 18.59 5.41 20 17.96 7.46 20 9.5V4h-5.5zm.33 9.41l-1.41 1.41 3.13 3.13L14.5 20H20v-5.5l-2.04 2.04-3.13-3.13z"/></svg>
      <span>Рандом</span>
    </button>
  </div>
  <div id="content">
    <div id="list-container"></div>
  </div>
</div>

<div id="player">
  <div class="player-inner">
    <div class="controls">
      <button class="control-btn" onclick="prevTrack()">
        <svg viewBox="0 0 24 24"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
      </button>
      <button class="control-btn play-btn" onclick="togglePlay()" id="play-icon">
        <svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>
      </button>
      <button class="control-btn" onclick="nextTrack()">
        <svg viewBox="0 0 24 24"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
      </button>
      <button class="control-btn" onclick="toggleRepeat()" id="repeat-btn" title="Повтор">
        <svg viewBox="0 0 24 24"><path d="M7 7h10v3l4-4-4-4v3H5v6h2V7zm10 10H7v-3l-4 4 4 4v-3h12v-6h-2v4z"/></svg>
      </button>
    </div>
    <audio id="audio" preload="none"></audio>
  </div>
</div>

<div id="modal">
  <div class="modal-content" id="modal-box"></div>
</div>

<script>
const $=s=>document.querySelector(s);
const audio = $('#audio');
const state={tracks:[], currentView:'likes', currentPlaylistId:null, qi:-1, shuffle:false, repeat:false, isSearch:false};
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(p,o){const r=await fetch(p,o);if(!r.ok)throw new Error(await r.text());return r.json()}

function toggleSidebar() { $('#sidebar').classList.toggle('open'); }
function closeMobileSidebar() { if(window.innerWidth <= 768) $('#sidebar').classList.remove('open'); }

audio.onended = () => { 
  if (state.repeat) playFrom(state.qi);
  else nextTrack(); 
};
audio.onplay = () => { $('#play-icon').innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>'; };
audio.onpause = () => { $('#play-icon').innerHTML = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>'; };

async function loadPlaylists(){
  const pls = await api('/api/playlists');
  $('#playlists').innerHTML = pls.map(p=>`
    <div class="nav-item" data-view="playlist" data-id="${p.id}" onclick="loadPlaylist(${p.id}); closeMobileSidebar()">
      <svg viewBox="0 0 24 24"><path d="M12 3v10.55c-.59-.34-1.27-.55-2-.55-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4V7h4V3h-6z"/></svg>
      ${esc(p.name)}
    </div>
  `).join('');
}

async function loadLikes(){
  state.currentView = 'likes'; state.isSearch = false;
  setActiveNav('likes');
  $('#list-container').innerHTML='<div class="empty">Загрузка...</div>';
  state.tracks = await api('/api/tracks');
  render();
}

async function loadWave(){
  state.currentView = 'wave'; state.isSearch = false;
  setActiveNav('wave');
  $('#list-container').innerHTML='<div class="empty">Собираю твою волну...</div>';
  try {
    state.tracks = await api('/api/wave');
    if (state.tracks.length === 0) {
      $('#list-container').innerHTML='<div class="empty">Недостаточно лайков для волны. Накидай треков!</div>';
      return;
    }
    render();
  } catch(e) {
    $('#list-container').innerHTML='<div class="empty">Алгоритм сломался. Попробуй еще раз.</div>';
  }
}

async function loadPlaylist(id){
  state.currentView = 'playlist'; state.currentPlaylistId = id; state.isSearch = false;
  setActiveNav('playlist', id);
  $('#list-container').innerHTML='<div class="empty">Загрузка...</div>';
  state.tracks = await api('/api/playlists/'+id);
  render();
}

function setActiveNav(view, id=null){
  document.querySelectorAll('.nav-item').forEach(el=>{
    el.classList.remove('active');
    if(el.dataset.view === view && (view !== 'playlist' || Number(el.dataset.id) === id)) el.classList.add('active');
  });
}

function render(){
  const l=$('#list-container');
  if(!state.tracks.length){l.innerHTML='<div class="empty">Тут пока пусто</div>';return}
  
  let html = `<div class="track-list">
    <div class="track-header">
      <div style="text-align:center">#</div><div>Название</div><div style="text-align:right">Действия</div>
    </div>`;
    
  html += state.tracks.map((t,i)=>`
    <div class="track ${state.qi===i?'playing':''}" onclick="playFrom(${i})">
      <div class="track-idx">${state.qi===i?'<svg viewBox="0 0 24 24" style="width:16px;height:16px;fill:var(--acc)"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>':i+1}</div>
      <div class="track-info">
        <div class="track-title">${esc(t.title)}</div>
        <div class="track-artist">${esc(t.artist||'Неизвестен')}</div>
      </div>
      <div class="track-actions">
        <button class="icon-btn" onclick="event.stopPropagation(); addTrackMenu(${i})">
          <svg viewBox="0 0 24 24"><path d="M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z"/></svg>
        </button>
      </div>
    </div>`).join('');
  l.innerHTML = html + `</div>`;
}

function playFrom(idx){
  state.qi = idx;
  const t = state.tracks[idx];
  render();
  
  $('#loading').style.display = 'block';
  audio.src = '/api/stream/' + t.id;
  audio.load();
  
  audio.play().then(() => {
    $('#loading').style.display = 'none';
  }).catch(e => {
    console.error("Play failed:", e);
    $('#loading').style.display = 'none';
    // УБРАН АВТО-СКИП. Теперь просто показываем ошибку.
    alert("Этот трек не грузится. Он может быть заблокирован или удален.");
  });
}

function nextTrack(){ if(state.qi + 1 < state.tracks.length) playFrom(state.qi + 1); }
function prevTrack(){ if(state.qi - 1 >= 0) playFrom(state.qi - 1); }
function togglePlay(){ 
  if(audio.paused) audio.play().catch(e=>alert("Трек недоступен")); 
  else audio.pause(); 
}

function toggleRepeat(){
  state.repeat = !state.repeat;
  const btn = $('#repeat-btn');
  if(state.repeat) btn.classList.add('active');
  else btn.classList.remove('active');
}

function toggleShuffle(){
  state.shuffle = !state.shuffle;
  const btn = $('#shuffle-btn');
  if(state.shuffle) {
    btn.classList.add('active');
    state.tracks.sort(() => Math.random() - 0.5);
    state.qi = -1; render();
  } else {
    btn.classList.remove('active');
    if(state.currentView === 'likes') loadLikes();
    else if(state.currentView === 'playlist') loadPlaylist(state.currentPlaylistId);
    else if(state.currentView === 'wave') loadWave();
  }
}

let st;$('#search').oninput=e=>{
  clearTimeout(st);
  st=setTimeout(async ()=>{
    const q = e.target.value.trim();
    if(!q) { loadLikes(); return; }
    state.isSearch = true; setActiveNav(null);
    $('#list-container').innerHTML='<div class="empty">Поиск...</div>';
    try {
      state.tracks = await api('/api/search?q='+encodeURIComponent(q));
      render();
    } catch(e) { $('#list-container').innerHTML='<div class="empty">Ничего не найдено</div>'; }
  }, 500);
};

function closeModal(){$('#modal').style.display='none'}
function importModal(){
  $('#modal-box').innerHTML = `
    <h3>Импорт из SoundCloud</h3>
    <div class="input-group"><label>Твой ник (или ссылка)</label><input id="sc-user" value="cekcyaji"></div>
    <div class="modal-actions">
      <button class="btn-ghost" onclick="closeModal()">Отмена</button>
      <button class="btn" onclick="startImport()">Загрузить</button>
    </div>
  `;
  $('#modal').style.display='flex';
}

async function startImport(){
  const user=$('#sc-user').value.trim(); if(!user) return;
  closeModal();
  $('#list-container').innerHTML='<div class="empty">Загружаю лайки...</div>';
  try {
    const {job}=await api('/api/import/sc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user})});
    const check = setInterval(async ()=>{
      const j = await api('/api/jobs/'+job);
      if(j.status==='done'||j.status==='error'){
        clearInterval(check);
        if(j.status==='error') alert('Ошибка: '+j.logs[0]);
        loadLikes();
      }
    }, 1000);
  } catch(e) { alert(e.message); loadLikes(); }
}

async function createPlaylist(){
  const name = prompt('Название плейлиста:');
  if(!name) return;
  await api('/api/playlists', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
  loadPlaylists();
}

async function addTrackMenu(idx) {
  const t = state.tracks[idx];
  const pls = await api('/api/playlists');
  if(!pls.length) return alert('Сначала создай плейлист!');
  const opts = pls.map((p,i)=>`${i+1}. ${p.name}`).join('\n');
  const choice = prompt(`В какой плейлист добавить?\n\n${opts}`);
  if(!choice) return;
  const p = pls[Number(choice)-1];
  if(p) {
    await api(`/api/playlists/${p.id}/add`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({track: t})});
    const btn = document.querySelectorAll('.track')[idx].querySelector('.icon-btn');
    btn.style.color = '#34c759';
    setTimeout(()=>btn.style.color='', 1000);
  }
}

loadPlaylists();
loadLikes();
</script>
</body>
</html>
"""

MANIFEST = {
    "name": "SCPlayer", "short_name": "SCPlayer", "start_url": "/",
    "display": "standalone", "background_color": "#000000", "theme_color": "#fa2d48",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"}],
}

def db():
    if not hasattr(_local, "c"):
        _local.c = sqlite3.connect(DB, check_same_thread=False)
        _local.c.row_factory = sqlite3.Row
        _local.c.execute("PRAGMA journal_mode=WAL")
        _local.c.executescript("""
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT, source_id TEXT UNIQUE, title TEXT, artist TEXT,
            genre TEXT, duration REAL, url TEXT, local_path TEXT,
            artwork_url TEXT, added_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS pt (
            pid INTEGER, tid INTEGER, pos INTEGER,
            PRIMARY KEY(pid, tid)
        );
        """)
    return _local.c

db()

def get_artist_from_data(e):
    artist = e.get("uploader") or e.get("artist")
    if not artist and " - " in e.get("title", ""):
        artist = e.get("title").split(" - ")[0]
    url = e.get("webpage_url") or e.get("url") or ""
    if not artist and "soundcloud.com/" in url:
        parts = url.split("soundcloud.com/")[-1].split("/")
        if parts and parts[0] not in ['you', 'discover', 'search', 'tags', 'stream']:
            artist = parts[0].replace("-", " ").title()
    return artist or "Неизвестен"

def upsert(t):
    c = db()
    c.execute("""INSERT INTO tracks (source,source_id,title,artist,genre,duration,url,local_path,artwork_url)
        VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET
        title=excluded.title, artist=COALESCE(excluded.artist,tracks.artist),
        genre=COALESCE(excluded.genre,tracks.genre),
        duration=COALESCE(excluded.duration,tracks.duration),
        url=COALESCE(excluded.url,tracks.url),
        local_path=COALESCE(excluded.local_path,tracks.local_path),
        artwork_url=COALESCE(excluded.artwork_url,tracks.artwork_url)""",
        (t.get("source"), str(t.get("source_id")), t.get("title") or "Untitled",
         t.get("artist"), t.get("genre"), t.get("duration"), t.get("url"),
         t.get("local_path"), t.get("artwork_url")))
    c.commit()
    return c.execute("SELECT id FROM tracks WHERE source_id=?", (str(t.get("source_id")),)).fetchone()["id"]

JOBS = {}
class Job:
    def __init__(self):
        self.id = uuid.uuid4().hex[:10]
        self.status = "running"
        self.logs = []
    def log(self, m): self.logs.append(m)
    def as_dict(self): return {"id": self.id, "status": self.status, "logs": self.logs}

def spawn(job, fn, *a, **kw):
    JOBS[job.id] = job
    def run():
        try:
            fn(*a, job=job, **kw)
            job.status = "done"
        except Exception as e:
            job.status = "error"
            job.log(f"ERROR: {e}")
    threading.Thread(target=run, daemon=True).start()
    return job

def sc_import(user, job):
    job.log(f"Загружаю лайки для {user}...")
    url = f"https://soundcloud.com/{user}/likes"
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist", "ignoreerrors": True}
    
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    entries = [e for e in (info.get("entries") or []) if e]
    job.log(f"Найдено {len(entries)} треков.")
    
    added = 0
    for e in entries:
        try:
            t_url = e.get("webpage_url") or e.get("url")
            tid = upsert({
                "source": "soundcloud",
                "source_id": e.get("id") or t_url,
                "title": e.get("title", "Untitled"),
                "artist": get_artist_from_data(e),
                "url": t_url,
            })
            if tid: added += 1
        except Exception: pass
    job.log(f"Успешно сохранено {added} треков.")

def sc_search(q, job):
    job.log(f"Поиск: {q}")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(f"scsearch15:{q}", download=False)
    entries = info.get("entries", [])
    results = []
    for e in entries:
        if not e: continue
        t_url = e.get("webpage_url") or e.get("url")
        tid = upsert({
            "source": "soundcloud",
            "source_id": e.get("id") or t_url,
            "title": e.get("title", "Untitled"),
            "artist": get_artist_from_data(e),
            "duration": e.get("duration"),
            "url": t_url,
        })
        results.append({"id": tid, "title": e.get("title"), "artist": get_artist_from_data(e), "url": t_url})
    return results

STREAM_CACHE = {}
def resolve_stream(t):
    if t["id"] in STREAM_CACHE and STREAM_CACHE[t["id"]][1] > time.time():
        return STREAM_CACHE[t["id"]][0]
        
    opts = {
        "quiet": True, 
        "no_warnings": True, 
        "skip_download": True,
        "format": "bestaudio/best" 
    }

    with yt_dlp.YoutubeDL(opts) as y:
        try:
            info = y.extract_info(t["url"], download=False)
            if not info: return None
            
            # Если есть прямой url, берем его
            direct = info.get("url")
            if direct and "m3u8" not in direct:
                STREAM_CACHE[t["id"]] = (direct, time.time() + 3600)
                return direct
                
            # Если нет, ищем среди форматов
            for f in info.get("formats", []):
                u = f.get("url")
                if u and "m3u8" not in u and f.get("protocol") in ("http", "https"):
                    STREAM_CACHE[t["id"]] = (u, time.time() + 3600)
                    return u
                    
        except Exception as e:
            print(f"Resolve error: {e}")
            
    return None

@app.route("/api/tracks")
def api_tracks():
    c = db()
    return jsonify([dict(r) for r in c.execute("SELECT * FROM tracks ORDER BY added_at DESC, id DESC").fetchall()])

@app.route("/api/wave")
def api_wave():
    c = db()
    artists_rows = c.execute("SELECT artist, COUNT(*) as cnt FROM tracks WHERE artist IS NOT NULL AND artist != 'Неизвестен' GROUP BY artist ORDER BY cnt DESC LIMIT 15").fetchall()
    if not artists_rows:
        return jsonify([])
        
    artists = [r["artist"] for r in artists_rows]
    random.shuffle(artists)
    selected_artists = artists[:3]
    
    results = []
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    
    for artist in selected_artists:
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info(f"scsearch5:{artist}", download=False)
                entries = info.get("entries", [])
                for e in entries:
                    if not e: continue
                    t_url = e.get("webpage_url") or e.get("url")
                    tid = upsert({
                        "source": "soundcloud",
                        "source_id": e.get("id") or t_url,
                        "title": e.get("title", "Untitled"),
                        "artist": get_artist_from_data(e),
                        "duration": e.get("duration"),
                        "url": t_url,
                    })
                    results.append({"id": tid, "title": e.get("title"), "artist": get_artist_from_data(e), "url": t_url})
        except Exception as e:
            print(f"Wave error for {artist}: {e}")
            
    random.shuffle(results)
    return jsonify(results)

@app.route("/api/playlists")
def api_playlists():
    c = db()
    return jsonify([dict(r) for r in c.execute("SELECT * FROM playlists").fetchall()])

@app.route("/api/playlists", methods=["POST"])
def api_create_playlist():
    name = request.json.get("name")
    c = db()
    c.execute("INSERT OR IGNORE INTO playlists (name) VALUES (?)", (name,))
    c.commit()
    return jsonify({"ok": True})

@app.route("/api/playlists/<int:pid>")
def api_playlist_tracks(pid):
    c = db()
    sql = "SELECT t.* FROM pt JOIN tracks t ON pt.tid = t.id WHERE pt.pid = ? ORDER BY pt.pos"
    return jsonify([dict(r) for r in c.execute(sql, (pid,)).fetchall()])

@app.route("/api/playlists/<int:pid>/add", methods=["POST"])
def api_playlist_add(pid):
    t = request.json.get("track")
    tid = upsert(t)
    c = db()
    c.execute("INSERT OR IGNORE INTO pt (pid, tid) VALUES (?, ?)", (pid, tid))
    c.commit()
    return jsonify({"ok": True})

@app.route("/api/search")
def api_search():
    q = request.args.get("q")
    job = Job()
    try:
        res = sc_search(q, job)
        return jsonify(res)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/import/sc", methods=["POST"])
def api_import_sc():
    b = request.json or {}
    j = spawn(Job(), sc_import, b.get("user"))
    return jsonify({"job": j.id})

@app.route("/api/jobs/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    return jsonify(j.as_dict() if j else {})

@app.route("/api/stream/<int:tid>")
def api_stream(tid):
    c = db()
    r = c.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
    if not r: abort(404)
    t = dict(r)
    
    if t.get("local_path") and os.path.exists(t["local_path"]):
        return send_file(t["local_path"], conditional=True)

    try:
        direct = resolve_stream(t)
        if not direct: abort(502, "Cannot extract stream")
        
        rng = request.headers.get("Range")
        h = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://soundcloud.com/"
        }
        if rng: h["Range"] = rng
        
        up = requests.get(direct, headers=h, stream=True, timeout=20)
        
        def gen():
            for ch in up.iter_content(65536):
                if ch: yield ch
                
        ctype = "audio/mpeg" 
        if ".m4a" in direct: ctype = "audio/mp4"
        
        hdr = {"Content-Type": ctype, "Accept-Ranges": "bytes"}
        for k in ("Content-Length", "Content-Range"):
            if k in up.headers: hdr[k] = up.headers[k]
            
        return Response(stream_with_context(gen()), status=up.status_code, headers=hdr)
    except Exception as e:
        print(f"STREAM ERROR: {e}")
        abort(500, "Stream error")

@app.route("/")
def index(): return INDEX_HTML

@app.route("/manifest.json")
def manifest(): return jsonify(MANIFEST)

@app.route("/sw.js")
def sw(): return Response("self.addEventListener('fetch',()=>{});", mimetype="application/javascript")

@app.route("/icon-192.png")
def icon192():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (192, 192), (250, 45, 72))
    ImageDraw.Draw(img).text((60, 80), "SC", fill="white")
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return send_file(buf, mimetype="image/png")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
