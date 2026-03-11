// app/static/js/player.js

// ==========================================
// 1. SETUP & SERVICE WORKER
// ==========================================
if ('serviceWorker' in navigator && !PREVIEW_MODE) {
    navigator.serviceWorker.register('/static/js/sw.js')
        .then(reg => console.log('✅ Service Worker Registered'))
        .catch(err => console.log('⚠️ SW Fail'));
}

// ==========================================
// 2. SOCKET & STATE MANAGEMENT
// ==========================================
const socket = PREVIEW_MODE ? null : io();
let zones = {}; // Stores active ZoneController instances: { 'zone_1': instance, 'zone_2': instance }
let currentLayoutHash = ''; // Changed from currentLayout to be more descriptive
let currentTickerHash = "";
let heartbeatInterval;
let backgroundMusicController = null;
let serverForceMuteZoneMedia = false;
const SYNC_ENDPOINT = String(API_ENDPOINT || '').replaceAll('&amp;', '&');

if (socket) {
    socket.on('connect', () => {
        console.log('Connected');
        sendHeartbeat();
        if (heartbeatInterval) clearInterval(heartbeatInterval);
        heartbeatInterval = setInterval(sendHeartbeat, 5000);
        fetchData();
    });
} else {
    // Preview mode: fetch immediately instead of waiting for a socket handshake.
    fetchData();
}

function sendHeartbeat() {
    if (!socket) return;
    socket.emit('screen_heartbeat', { screen_id: SCREEN_ID, token: SCREEN_TOKEN || '' });
}

if (socket) {
    socket.on('playlist_update', fetchData);
    socket.on('ticker_update', (data) => updateTicker(data.message, data.active));
    socket.on('identify_screen', (data) => showIdentityOverlay(data.name));
    socket.on('emergency_broadcast', (data) => {
        const overlay = document.getElementById('emergency-overlay');
        const msg = document.getElementById('emergency-msg');
        if (data.active) {
            msg.innerText = data.message || 'EMERGENCY ALERT';
            overlay.style.display = 'flex';
            // Optional: Pause all zones?
        } else {
            overlay.style.display = 'none';
            // Resume handled by zone logic
        }
    });
}

// ==========================================
// 3. YOUTUBE API GLOBAL LOADER
// ==========================================
let isYouTubeReady = false; // Add this flag
var tag = document.createElement('script');
tag.src = "https://www.youtube.com/iframe_api";
var firstScriptTag = document.getElementsByTagName('script')[0];
firstScriptTag.parentNode.insertBefore(tag, firstScriptTag);
// Global callback required by YouTube
window.onYouTubeIframeAPIReady = function() { 
    console.log("✅ YT Ready"); 
    isYouTubeReady = true; 
}


// ==========================================
// 4. BACKGROUND MUSIC CONTROLLER
// ==========================================
class BackgroundMusicController {
    constructor() {
        this.sequence = null;
        this.sequenceHash = '';
        this.currentIndex = -1;
        this.masterVolume = 1;
        this.progressTimer = null;
        this.currentTrack = null;
        this.awaitingUserGesture = false;
        this.resumeRetryTimer = null;

        this.audio = document.createElement('audio');
        this.audio.preload = 'auto';
        this.audio.autoplay = true;
        this.audio.style.display = 'none';
        // Mark background-sequence audio so parent preview muting can skip it.
        this.audio.dataset.bgSequenceAudio = '1';
        document.body.appendChild(this.audio);

        this.audio.onended = () => this.playNext();
        this.audio.onerror = () => this.playNext();
        this.bindUserGestureResume();
    }

    setMasterVolume(globalVolume) {
        const parsed = Number(globalVolume);
        const safe = Number.isFinite(parsed) ? Math.min(Math.max(parsed, 0), 100) : 100;
        this.masterVolume = safe / 100;
        this.updateVolumeEnvelope();
    }

    setSequence(sequencePayload) {
        const nextHash = JSON.stringify(sequencePayload || null);
        if (nextHash === this.sequenceHash) return;
        this.sequenceHash = nextHash;

        if (!sequencePayload || !Array.isArray(sequencePayload.items) || sequencePayload.items.length === 0) {
            this.stop();
            return;
        }

        this.sequence = {
            id: sequencePayload.id,
            name: sequencePayload.name || 'Background Music',
            loop_enabled: sequencePayload.loop_enabled !== false,
            items: sequencePayload.items.slice()
        };
        this.currentIndex = -1;
        this.resetTrackState();
        this.playNext();
    }

    isActive() {
        return !!(this.sequence && Array.isArray(this.sequence.items) && this.sequence.items.length);
    }

    stop() {
        this.sequence = null;
        this.currentIndex = -1;
        this.resetTrackState();
    }

    resetTrackState() {
        if (this.progressTimer) {
            clearInterval(this.progressTimer);
            this.progressTimer = null;
        }
        if (this.resumeRetryTimer) {
            clearInterval(this.resumeRetryTimer);
            this.resumeRetryTimer = null;
        }
        this.currentTrack = null;
        try {
            this.audio.pause();
            this.audio.removeAttribute('src');
            this.audio.load();
        } catch (e) {}
    }

    playNext() {
        if (!this.isActive()) {
            this.stop();
            return;
        }

        this.currentIndex += 1;
        if (this.currentIndex >= this.sequence.items.length) {
            if (!this.sequence.loop_enabled) {
                this.stop();
                return;
            }
            this.currentIndex = 0;
        }

        const track = this.sequence.items[this.currentIndex];
        if (!track || !track.url) {
            this.playNext();
            return;
        }
        this.playTrack(track);
    }

    playTrack(track) {
        this.resetTrackState();
        this.currentTrack = track;

        const startOffset = this.safeNonNegative(track.start_offset_sec);
        const endOffset = this.safeOptionalEnd(track.end_offset_sec, startOffset);
        const fadeIn = this.safeNonNegative(track.fade_in_sec);
        const fadeOut = this.safeNonNegative(track.fade_out_sec);

        this.currentTrack._runtime = {
            startOffset,
            endOffset,
            fadeIn,
            fadeOut
        };

        const onLoaded = () => {
            try {
                if (startOffset > 0 && Number.isFinite(this.audio.duration) && startOffset < this.audio.duration) {
                    this.audio.currentTime = startOffset;
                }
            } catch (e) {}

            this.updateVolumeEnvelope();

            this.progressTimer = setInterval(() => {
                if (!this.currentTrack) return;
                const now = this.audio.currentTime || 0;

                if (endOffset !== null && now >= endOffset) {
                    this.playNext();
                    return;
                }

                this.updateVolumeEnvelope();
            }, 120);
        };

        this.audio.onloadedmetadata = onLoaded;
        this.audio.src = track.url;
        this.audio.load();
        this.audio.muted = true;
        this.audio.play().then(() => {
            this.awaitingUserGesture = false;
            this.audio.muted = false;
            this.updateVolumeEnvelope();
        }).catch((err) => {
            this.awaitingUserGesture = true;
            this.startAutoResumeRetry();
            console.warn('Background music autoplay failed:', err);
        });
    }

    bindUserGestureResume() {
        const resume = () => {
            if (!this.awaitingUserGesture || !this.currentTrack) return;
            this.audio.play().then(() => {
                this.awaitingUserGesture = false;
                if (this.resumeRetryTimer) {
                    clearInterval(this.resumeRetryTimer);
                    this.resumeRetryTimer = null;
                }
                this.audio.muted = false;
                this.updateVolumeEnvelope();
            }).catch(() => {});
        };
        ['pointerdown', 'touchstart', 'keydown'].forEach((evt) => {
            window.addEventListener(evt, resume, { passive: true });
        });
    }

    startAutoResumeRetry() {
        if (this.resumeRetryTimer) return;
        this.resumeRetryTimer = setInterval(() => {
            if (!this.awaitingUserGesture || !this.currentTrack) {
                clearInterval(this.resumeRetryTimer);
                this.resumeRetryTimer = null;
                return;
            }
            this.audio.play().then(() => {
                this.awaitingUserGesture = false;
                clearInterval(this.resumeRetryTimer);
                this.resumeRetryTimer = null;
                this.audio.muted = false;
                this.updateVolumeEnvelope();
            }).catch(() => {});
        }, 1500);
    }

    updateVolumeEnvelope() {
        if (!this.currentTrack || !this.currentTrack._runtime) return;

        const runtime = this.currentTrack._runtime;
        const currentTime = this.audio.currentTime || 0;
        const trackStart = runtime.startOffset || 0;
        const fadeIn = runtime.fadeIn || 0;
        const fadeOut = runtime.fadeOut || 0;

        let trackEnd = runtime.endOffset;
        if (trackEnd === null && Number.isFinite(this.audio.duration)) {
            trackEnd = this.audio.duration;
        }

        const elapsed = Math.max(currentTime - trackStart, 0);
        const inFactor = fadeIn > 0 ? Math.min(elapsed / fadeIn, 1) : 1;

        let outFactor = 1;
        if (fadeOut > 0 && Number.isFinite(trackEnd)) {
            const remaining = Math.max(trackEnd - currentTime, 0);
            outFactor = Math.min(Math.max(remaining / fadeOut, 0), 1);
        }

        const envelope = Math.min(inFactor, outFactor);
        this.audio.volume = Math.min(Math.max(this.masterVolume * envelope, 0), 1);
    }

    safeNonNegative(value) {
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return 0;
        return Math.max(parsed, 0);
    }

    safeOptionalEnd(value, startOffset) {
        const parsed = Number(value);
        if (!Number.isFinite(parsed)) return null;
        if (parsed <= startOffset) return null;
        return parsed;
    }
}

// ==========================================
// 5. ZONE CONTROLLER (The Playback Engine)
// ==========================================
class ZoneController {
    constructor(containerId, playlist, zoneConfig, globalVolume, volumeOverride, forceMute = false) {
        this.containerId = containerId;
        this.container = document.getElementById(containerId);
        this.playlist = playlist || [];
        this.ytPlayer = null;
        this.forceMute = !!forceMute;

        const zVol = (zoneConfig && zoneConfig.volume !== undefined) ? zoneConfig.volume : 100;
        const gVol = (globalVolume !== undefined) ? globalVolume : 100;

        if (this.forceMute) {
            this.volumeFactor = 0;
            console.log(`[${containerId}] Volume: muted (Background Music Override)`);
        } else if (volumeOverride) {
            this.volumeFactor = (gVol / 100); 
            console.log(`[${containerId}] Volume: ${gVol}% (Global Override)`);
        } else {
            this.volumeFactor = (zVol / 100) * (gVol / 100);
            console.log(`[${containerId}] Volume: ${Math.round(this.volumeFactor*100)}% (Mixed)`);
        }

        this.currentIndex = -1;
        this.timer = null;
        
        if (this.playlist.length > 0) {
            this.playNext();
        } else {
            this.showEmpty();
        }
    }

    clearActiveMedia() {
        if (this.timer) {
            clearTimeout(this.timer);
            this.timer = null;
        }

        // Stop native media elements (video/audio/web embeds that may continue briefly).
        this.container.querySelectorAll('video, audio').forEach((media) => {
            try {
                media.pause();
                media.currentTime = 0;
            } catch (e) {}
        });

        // Explicitly destroy YT instance to prevent hidden/background audio.
        if (this.ytPlayer && typeof this.ytPlayer.destroy === 'function') {
            try {
                this.ytPlayer.destroy();
            } catch (e) {}
        }
        this.ytPlayer = null;
    }

    // --- Apply Volume Immediately ---
    applyVolume(zoneConfig, globalVolume, volumeOverride, forceMute = this.forceMute) {
        this.forceMute = !!forceMute;
        // 1. Recalculate Factor
        const zVol = (zoneConfig && zoneConfig.volume !== undefined) ? zoneConfig.volume : 100;
        const gVol = (globalVolume !== undefined) ? globalVolume : 100;

        if (this.forceMute) {
            this.volumeFactor = 0;
        } else if (volumeOverride) {
            this.volumeFactor = (gVol / 100);
        } else {
            this.volumeFactor = (zVol / 100) * (gVol / 100);
        }

        const volInt = Math.round(this.volumeFactor * 100);

        // 2. Update Active Video Element
        const vid = this.container.querySelector('video');
        if (vid) {
            vid.volume = this.volumeFactor;
            vid.muted = (this.volumeFactor === 0);
        }

        // 3. Update Active YouTube Element
        // Use stored instance for reliability
        if (this.ytPlayer && typeof this.ytPlayer.setVolume === 'function') {
            this.ytPlayer.setVolume(volInt);
            if (volInt > 0 && this.ytPlayer.isMuted()) {
                this.ytPlayer.unMute();
            } else if (volInt === 0 && !this.ytPlayer.isMuted()) {
                this.ytPlayer.mute();
            }
        }
    }

    updatePlaylist(newPlaylist) {
        // Only reset if playlist content actually changed
        if (JSON.stringify(newPlaylist) !== JSON.stringify(this.playlist)) {
            console.log(`🔄 Zone [${this.containerId}] updated`);
            this.playlist = newPlaylist;
            this.currentIndex = -1;
            if (this.timer) clearTimeout(this.timer);
            this.playNext();
        }
    }

    showEmpty() {
        this.container.innerHTML = '<div class="h-100 d-flex align-items-center justify-content-center text-muted small" style="background-color: #000; color: #555;">No Content</div>';
    }

    // --- SCHEDULING LOGIC ---
    isPlayable(item) {
        if (!item) return false;
        const now = new Date();

        // 1. Date Range
        if (item.start_date) {
            if (now < new Date(item.start_date + "T00:00:00")) return false;
        }
        if (item.end_date) {
            if (now > new Date(item.end_date + "T23:59:59")) return false;
        }

        // 2. Time Range
        if (item.start_time && item.end_time) {
            const currentMins = now.getHours() * 60 + now.getMinutes();
            const [sH, sM] = item.start_time.split(':').map(Number);
            const [eH, eM] = item.end_time.split(':').map(Number);
            const startMins = sH * 60 + sM;
            const endMins = eH * 60 + eM;
            if (currentMins < startMins || currentMins > endMins) return false;
        }

        // 3. Days of Week
        if (item.days) {
            const currentDay = now.getDay().toString();
            if (!item.days.split(',').includes(currentDay)) return false;
        }
        return true;
    }

    playNext() {
        if (this.playlist.length === 0) return this.showEmpty();

        // Advance Index
        this.currentIndex = (this.currentIndex + 1) % this.playlist.length;
        let item = this.playlist[this.currentIndex];

        // Schedule Check Loop
        let attempts = 0;
        let idx = this.currentIndex;
        
        while (!this.isPlayable(item) && attempts < this.playlist.length) {
            console.log(`[${this.containerId}] Skipping item ${item.id} (Schedule)`);
            idx = (idx + 1) % this.playlist.length;
            item = this.playlist[idx];
            attempts++;
        }

        // No valid items found?
        if (attempts >= this.playlist.length) {
            this.container.innerHTML = '<div class="h-100 d-flex align-items-center justify-content-center text-white bg-dark"><h5>No scheduled content</h5></div>';
            this.timer = setTimeout(() => this.playNext(), 10000); // Check again in 10s
            return;
        }

        // We found a playable item, update index
        this.currentIndex = idx;
        this.render(item);
    }

    render(item) {
        this.clearActiveMedia();
        this.container.innerHTML = ''; // Clear previous content
        const style = 'width:100%; height:100%; object-fit: contain; display: block;';
        const slideClass = 'slide active';

        // --- 1. VIDEO ---
        if (item.type === 'video') {
            const vid = document.createElement('video');
            vid.src = item.url;
            vid.autoplay = true; 
            // Apply Calculated Volume
            vid.volume = this.volumeFactor;
            vid.muted = (this.volumeFactor === 0);
            vid.playsInline = true;
            vid.className = slideClass;
            vid.style.cssText = style;
            
            vid.onended = () => this.playNext();
            vid.onerror = () => this.playNext();
            this.container.appendChild(vid);
            return; // Video controls its own timing
        }

        // --- 2. YOUTUBE ---
        else if (item.type === 'youtube') {
            const playerId = `yt-${this.containerId}-${Date.now()}`;
            const wrapper = document.createElement('div');
            wrapper.id = playerId;
            wrapper.style.cssText = "width:100%; height:100%; overflow:hidden;";
            this.container.appendChild(wrapper);

            if (!isYouTubeReady || typeof YT === 'undefined' || !YT.Player) {
                setTimeout(() => this.render(item), 500);
                return;
            }

            const vol = Math.round(this.volumeFactor * 100);

            // SAVE INSTANCE to this.ytPlayer
            this.ytPlayer = new YT.Player(playerId, {
                height: '100%',
                width: '100%',
                videoId: item.filename,
                playerVars: {
                    autoplay: 1,
                    controls: 0,
                    rel: 0,
                    modestbranding: 1,
                    playsinline: 1,
                    showinfo: 0,
                    autohide: 1,
                    mute: (vol === 0) ? 1 : 0,
                    // --- SECURITY UPDATES ---
                    disablekb: 1,       // 1. Disable Keyboard Controls
                    fs: 0,              // 2. Disable Fullscreen Button
                    iv_load_policy: 3   // 3. Hide Annotations
                },
                events: {
                    onReady: (event) => {
                        event.target.setVolume(vol);
                        if (vol > 0) event.target.unMute();
                        event.target.playVideo();
                        
                        // 4. Disable Mouse Interaction
                        const iframe = event.target.getIframe();
                        if (iframe) {
                            iframe.style.pointerEvents = "none";
                            iframe.referrerPolicy = "no-referrer";
                        }
                    },
                    onStateChange: (event) => {
                        // Always advance on end for YouTube items.
                        if (event.data === YT.PlayerState.ENDED) {
                            this.playNext();
                        }
                    },
                    onError: () => this.playNext()
                }
            });
        }

        // --- 3. WEB ---
        else if (item.type === 'web') {
            const safeUrl = coerceSafeHttpUrl(item.url);
            if (!safeUrl) {
                this.playNext();
                return;
            }
            const el = document.createElement('iframe');
            el.src = safeUrl;
            el.className = slideClass;
            el.style.cssText = "width:100%; height:100%; border:none;";
            el.referrerPolicy = "no-referrer";
            this.container.appendChild(el);
        }

        // --- 4. IMAGE ---
        else {
            const el = document.createElement('img');
            el.src = item.url;
            el.className = slideClass;
            el.style.cssText = style;
            el.onerror = () => this.playNext();
            this.container.appendChild(el);
        }

        // --- DURATION HANDLER ---
        // YouTube should run to natural end; forcing a timer restarts short clips early.
        if (item.type !== 'youtube' && item.duration > 0) {
            this.timer = setTimeout(() => this.playNext(), item.duration);
        } else {
            console.log(`[${this.containerId}] Playing forever`);
        }
    }
}

function coerceSafeHttpUrl(rawUrl) {
    try {
        const parsed = new URL(String(rawUrl || ''), window.location.origin);
        const protocol = (parsed.protocol || '').toLowerCase();
        if (protocol !== 'http:' && protocol !== 'https:') return null;
        return parsed.href;
    } catch (e) {
        return null;
    }
}

// ==========================================
// 5. MAIN FETCH & LAYOUT LOGIC
// ==========================================
async function fetchData() {
    try {
        const loader = document.getElementById('loader');
        if(loader) loader.style.display = 'none'; // Hide global loader once data arrives
        
        const res = await fetch(SYNC_ENDPOINT);
        if (!res.ok) throw new Error("API Error");
        const data = await res.json();

        // 1. Ticker
        if (`${data.ticker.active}-${data.ticker.message}` !== currentTickerHash) {
            updateTicker(data.ticker.message, data.ticker.active);
            currentTickerHash = `${data.ticker.active}-${data.ticker.message}`;
        }

        // 2. Layout Management (DYNAMIC)
        // We hash the layout configuration array to detect changes
        const newLayoutHash = JSON.stringify(data.layout_config);
        const globalVolume = data.global_volume;
        const volumeOverride = data.volume_override;
        if (!backgroundMusicController) {
            backgroundMusicController = new BackgroundMusicController();
        }
        backgroundMusicController.setMasterVolume(globalVolume);
        backgroundMusicController.setSequence(data.background_music || null);
        serverForceMuteZoneMedia = !!data.force_mute_zone_media;
        const forceMuteZoneMedia = serverForceMuteZoneMedia || backgroundMusicController.isActive();
        if (newLayoutHash !== currentLayoutHash) {
            console.log(`📐 Layout Change Detected. Rebuilding DOM...`);
            buildLayout(data.layout_config);
            currentLayoutHash = newLayoutHash;
            zones = {}; // Clear old controllers as DOM elements are new
        }

        // 3. Zone Updates
        // data.zones = { 'zone_1': [items...], 'zone_2': [items...] }
        Object.keys(data.zones).forEach(zoneId => {
            // Check if this zone exists in our built DOM
            if (document.getElementById(zoneId)) {

                const zoneConfig = (data.layout_config || []).find(z => z.id === zoneId) || { volume: 100 };

                if (!zones[zoneId]) {
                    zones[zoneId] = new ZoneController(
                        zoneId,
                        data.zones[zoneId],
                        zoneConfig,
                        globalVolume,
                        volumeOverride,
                        forceMuteZoneMedia
                    );
                } else {
                    zones[zoneId].applyVolume(zoneConfig, globalVolume, volumeOverride, forceMuteZoneMedia);
                    zones[zoneId].updatePlaylist(data.zones[zoneId]);
                }
            }
        });

    } catch (e) { console.warn("⚠️ Sync Error:", e); }
}

function buildLayout(config) {
    const stage = document.getElementById('stage');
    stage.innerHTML = ''; // Wipe clean
    stage.style.display = 'block'; // Ensure block display for absolute positioning
    stage.style.position = 'relative';
    stage.style.width = '100%';
    stage.style.height = '100%';
    stage.style.backgroundColor = '#000';

    if (!config || config.length === 0) {
        console.warn("Empty layout config, creating default fullscreen zone.");
        config = [{ id: 'zone_1', top: 0, left: 0, width: 100, height: 100, z: 1 }];
    }
    
    config.forEach(z => {
        const div = document.createElement('div');
        div.id = z.id; // e.g., "zone_1"
        div.style.position = 'absolute';
        div.style.top = z.top + '%';
        div.style.left = z.left + '%';
        div.style.width = z.width + '%';
        div.style.height = z.height + '%';
        div.style.zIndex = z.z || 1;
        div.style.overflow = 'hidden';
        div.style.backgroundColor = '#000'; // Default black background
        
        // Optional: Borders for visual separation if desired, or handle in CSS
        // div.style.border = '1px solid #111'; 
        
        stage.appendChild(div);
    });
}

function updateTicker(msg, active) {
    const bar = document.getElementById('ticker-bar');
    const text = document.getElementById('ticker-text');
    if (active && msg) { 
        text.innerText = msg; 
        bar.style.display = 'flex'; 
    } else { 
        bar.style.display = 'none'; 
    }
}

function showIdentityOverlay(screenName) {
    // 1. Check if overlay exists, create if not
    let overlay = document.getElementById('identity-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'identity-overlay';
        
        // CSS for the Overlay (Big, Centered, on top of everything)
        Object.assign(overlay.style, {
            position: 'fixed',
            top: '0',
            left: '0',
            width: '100vw',
            height: '100vh',
            backgroundColor: 'rgba(0, 0, 0, 0.85)',
            color: '#fff',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            zIndex: '999999', // Ensure it's on top of everything
            opacity: '0',
            transition: 'opacity 0.3s ease'
        });
        
        document.body.appendChild(overlay);
    }

    // 2. Set Content
    overlay.innerHTML = `
        <div style="font-size: 8vw; font-weight: bold; text-align: center; text-shadow: 0 0 20px #000;">${screenName}</div>
    `;

    // 3. Show
    // Force reflow to ensure transition works if it was just created
    void overlay.offsetWidth; 
    overlay.style.opacity = '1';

    // 4. Hide after 5 seconds
    setTimeout(() => {
        overlay.style.opacity = '0';
    }, 5000);
}

// ==========================================
// 6. EXPOSE PREVIEW CONTROLS (For Layout Designer)
// ==========================================
window.setPreviewVolume = (vol) => {
    const forceMuteZoneMedia = serverForceMuteZoneMedia || (backgroundMusicController ? backgroundMusicController.isActive() : false);
    if (backgroundMusicController) {
        backgroundMusicController.setMasterVolume(vol);
    }
    // Iterate over all active zones and force volume update
    Object.keys(zones).forEach(key => {
        if(zones[key]) {
            // Apply volume as global override (since this is preview mode)
            zones[key].applyVolume(null, vol, true, forceMuteZoneMedia);
        }
    });
};

