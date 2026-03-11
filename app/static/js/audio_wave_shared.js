(function () {
    if (window.AudioWaveShared) return;

    const waveformCache = new Map();
    let audioContext = null;

    function clamp(value, min, max) {
        return Math.max(min, Math.min(max, value));
    }

    function getAudioContext() {
        if (!audioContext) {
            audioContext = new (window.AudioContext || window.webkitAudioContext)();
        }
        return audioContext;
    }

    function formatClock(seconds) {
        const safe = Math.max(0, Number(seconds) || 0);
        const mins = Math.floor(safe / 60);
        const secs = Math.floor(safe % 60);
        return `${mins}:${String(secs).padStart(2, '0')}`;
    }

    function detectSilencePadding(channel, sampleRate) {
        if (!channel || !channel.length || !sampleRate) {
            return { leadingSilenceSec: 0, trailingSilenceSec: 0 };
        }

        let maxPeak = 0;
        for (let i = 0; i < channel.length; i += 256) {
            const amp = Math.abs(channel[i]);
            if (amp > maxPeak) maxPeak = amp;
        }
        const dynamicThreshold = Math.max(0.0008, maxPeak * 0.02);
        const threshold = clamp(dynamicThreshold, 0.0008, 0.015);
        const step = 512;
        const len = channel.length;

        let firstNonSilent = len;
        for (let i = 0; i < len; i += step) {
            const end = Math.min(len, i + step);
            let peak = 0;
            for (let j = i; j < end; j++) {
                const amp = Math.abs(channel[j]);
                if (amp > peak) peak = amp;
            }
            if (peak > threshold) {
                firstNonSilent = i;
                break;
            }
        }

        let lastNonSilent = -1;
        for (let i = len - 1; i >= 0; i -= step) {
            const start = Math.max(0, i - step + 1);
            let peak = 0;
            for (let j = i; j >= start; j--) {
                const amp = Math.abs(channel[j]);
                if (amp > peak) peak = amp;
            }
            if (peak > threshold) {
                lastNonSilent = i;
                break;
            }
        }

        if (firstNonSilent >= len || lastNonSilent < 0 || lastNonSilent < firstNonSilent) {
            return { leadingSilenceSec: 0, trailingSilenceSec: 0 };
        }

        const leadingSilenceSec = clamp(firstNonSilent / sampleRate, 0, 8);
        const trailingSilenceSec = clamp((len - 1 - lastNonSilent) / sampleRate, 0, 8);
        return { leadingSilenceSec, trailingSilenceSec };
    }

    function getTimeline(waveform, mediaDuration, explicitOffsetSec = null) {
        const decodedDuration = Math.max(0, Number(waveform && waveform.duration) || 0);
        const mediaDurationRaw = Math.max(0, Number(mediaDuration) || 0);
        const safeMediaDuration = mediaDurationRaw > 0 ? mediaDurationRaw : decodedDuration;
        const leadingSilenceSec = Math.max(0, Number(waveform && waveform.leadingSilenceSec) || 0);
        const trailingSilenceSec = Math.max(0, Number(waveform && waveform.trailingSilenceSec) || 0);
        const paddingGap = Math.max(0, decodedDuration - safeMediaDuration);

        let sampleStartSec = 0;
        if (Number.isFinite(explicitOffsetSec)) {
            sampleStartSec = clamp(Number(explicitOffsetSec) || 0, 0, paddingGap || 8);
        } else {
            if (paddingGap > 0.03) {
                sampleStartSec = clamp(leadingSilenceSec, 0, paddingGap);
            }
            if (sampleStartSec < 0.025) sampleStartSec = 0;
        }

        let sampleWindowDuration = safeMediaDuration > 0 ? safeMediaDuration : decodedDuration;
        if (decodedDuration > 0) {
            sampleWindowDuration = Math.min(sampleWindowDuration, decodedDuration);
            if (sampleStartSec + sampleWindowDuration > decodedDuration) {
                sampleStartSec = Math.max(0, decodedDuration - sampleWindowDuration);
            }
        }

        const sampleStartRatio = decodedDuration > 0 ? clamp(sampleStartSec / decodedDuration, 0, 1) : 0;
        const sampleEndRatio = decodedDuration > 0
            ? clamp((sampleStartSec + sampleWindowDuration) / decodedDuration, sampleStartRatio, 1)
            : 1;

        const visualDuration = Math.max(0.001, sampleWindowDuration || safeMediaDuration || decodedDuration || 0);
        const toVisualTime = (mediaSec) => clamp(Number(mediaSec) || 0, 0, visualDuration);
        const toMediaTime = (visualSec) => clamp(Number(visualSec) || 0, 0, visualDuration);
        const mediaToRatio = (mediaSec) => visualDuration > 0 ? (toVisualTime(mediaSec) / visualDuration) : 0;
        const ratioToMediaTime = (ratio) => clamp(Number(ratio) || 0, 0, 1) * visualDuration;

        return {
            mediaDuration: visualDuration,
            decodedDuration,
            visualDuration,
            offsetSec: sampleStartSec,
            sampleStartSec,
            sampleWindowDuration,
            sampleStartRatio,
            sampleEndRatio,
            leadingSilenceSec,
            trailingSilenceSec,
            toVisualTime,
            toMediaTime,
            mediaToRatio,
            ratioToMediaTime
        };
    }

    async function getWaveform(url, bucketCount = 1200) {
        if (!url) return { duration: 0, samples: [], leadingSilenceSec: 0, trailingSilenceSec: 0 };
        const key = `${bucketCount}|${url}`;
        if (waveformCache.has(key)) return waveformCache.get(key);

        const promise = (async () => {
            const response = await fetch(url);
            const arrayBuffer = await response.arrayBuffer();
            const ctx = getAudioContext();
            const decoded = await ctx.decodeAudioData(arrayBuffer.slice(0));

            const channel = decoded.getChannelData(0);
            const buckets = Math.max(64, Number(bucketCount) || 1200);
            const blockSize = Math.max(1, Math.floor(channel.length / buckets));
            const samples = new Array(buckets).fill(0).map((_, i) => {
                const start = i * blockSize;
                const end = Math.min(channel.length, start + blockSize);
                let peak = 0;
                for (let j = start; j < end; j++) {
                    const amp = Math.abs(channel[j]);
                    if (amp > peak) peak = amp;
                }
                return peak;
            });
            const silence = detectSilencePadding(channel, decoded.sampleRate || 0);
            return {
                duration: Number(decoded.duration || 0),
                samples,
                leadingSilenceSec: Number(silence.leadingSilenceSec || 0),
                trailingSilenceSec: Number(silence.trailingSilenceSec || 0)
            };
        })();

        const guarded = promise
            .then((payload) => {
                const safe = payload || { duration: 0, samples: [], leadingSilenceSec: 0, trailingSilenceSec: 0 };
                if (!safe.duration && (!safe.samples || !safe.samples.length)) {
                    waveformCache.delete(key);
                }
                return safe;
            })
            .catch(() => {
                waveformCache.delete(key);
                return { duration: 0, samples: [], leadingSilenceSec: 0, trailingSilenceSec: 0 };
            });

        waveformCache.set(key, guarded);
        return guarded;
    }

    function ensureCanvas(canvas) {
        const rect = canvas.getBoundingClientRect();
        const cssWidth = Math.max(1, Math.round(rect.width || canvas.clientWidth || 1));
        const hintedHeight = Number(canvas.dataset.waveHeight) || Number(canvas.getAttribute('height')) || 88;
        const cssHeight = Math.max(1, Math.round(rect.height || canvas.clientHeight || hintedHeight));
        const dpr = Math.max(1, Math.min(window.devicePixelRatio || 1, 2));
        const pixelWidth = Math.max(1, Math.round(cssWidth * dpr));
        const pixelHeight = Math.max(1, Math.round(cssHeight * dpr));

        if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
            canvas.width = pixelWidth;
            canvas.height = pixelHeight;
        }
        const isFillCanvas = canvas.classList.contains('h-100') || canvas.dataset.waveFill === 'true';
        if (!isFillCanvas && !canvas.style.height && hintedHeight) {
            canvas.style.height = `${hintedHeight}px`;
        }
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        return { ctx, width: cssWidth, height: cssHeight };
    }

    function draw(canvas, options = {}) {
        if (!canvas) return;
        const { ctx, width, height } = ensureCanvas(canvas);
        const samples = Array.isArray(options.samples) ? options.samples : [];
        const duration = Math.max(0, Number(options.duration) || 0);
        const explicitOffsetSec = Number.isFinite(options.visualOffsetSec) ? Number(options.visualOffsetSec) : null;
        const timeline = (options.timeline && typeof options.timeline.mediaToRatio === 'function')
            ? options.timeline
            : getTimeline({ duration }, duration, explicitOffsetSec);
        const mediaDuration = Math.max(0, Number(timeline.mediaDuration) || duration);
        const startSec = Math.max(0, Number(options.startSec) || 0);
        const endSec = mediaDuration > 0
            ? Math.max(startSec, Math.min(mediaDuration, Number(options.endSec) || mediaDuration))
            : 0;
        const playheadSec = Number.isFinite(options.playheadSec) ? options.playheadSec : null;

        const theme = Object.assign({
            background: '#0f172a',
            wave: '#0d6efd',
            rangeFill: 'rgba(13,110,253,0.20)',
            rangeEdge: '#0d6efd',
            playhead: '#38bdf8'
        }, options.theme || {});

        ctx.clearRect(0, 0, width, height);
        ctx.fillStyle = theme.background;
        ctx.fillRect(0, 0, width, height);

        if (samples.length) {
            ctx.strokeStyle = theme.wave;
            ctx.lineWidth = 1;
            const mid = Math.floor(height / 2);
            const startRatio = clamp(Number(timeline.sampleStartRatio), 0, 1);
            const endRatio = clamp(Number(timeline.sampleEndRatio), startRatio, 1);
            const sampleStart = Math.max(0, Math.min(samples.length - 1, Math.floor(startRatio * (samples.length - 1))));
            const sampleEnd = Math.max(sampleStart + 1, Math.min(samples.length, Math.ceil(endRatio * samples.length)));
            const span = Math.max(1, sampleEnd - sampleStart);
            let localPeak = 0;
            for (let i = sampleStart; i < sampleEnd; i++) {
                const v = Math.abs(samples[i] || 0);
                if (v > localPeak) localPeak = v;
            }
            const peakNorm = localPeak > 0.000001 ? localPeak : 1;
            for (let x = 0; x < width; x++) {
                const ratio = width > 1 ? (x / (width - 1)) : 0;
                const sampleIndex = sampleStart + Math.floor(ratio * span);
                const raw = Math.abs(samples[Math.min(samples.length - 1, sampleIndex)] || 0);
                const normalized = Math.min(1, raw / peakNorm);
                const amp = Math.max(1, normalized * (height * 0.44));
                ctx.beginPath();
                ctx.moveTo(x + 0.5, mid - amp);
                ctx.lineTo(x + 0.5, mid + amp);
                ctx.stroke();
            }
        } else {
            ctx.strokeStyle = 'rgba(148, 163, 184, 0.35)';
            ctx.lineWidth = 1;
            const y = Math.floor(height / 2) + 0.5;
            ctx.beginPath();
            ctx.moveTo(0, y);
            ctx.lineTo(width, y);
            ctx.stroke();
        }

        let startX = 0;
        let endX = 0;
        if (mediaDuration > 0 && endSec > startSec) {
            startX = Math.max(0, Math.min(width, timeline.mediaToRatio(startSec) * width));
            endX = Math.max(startX, Math.min(width, timeline.mediaToRatio(endSec) * width));

            if (options.showRange !== false) {
                ctx.fillStyle = theme.rangeFill;
                ctx.fillRect(startX, 0, endX - startX, height);
                ctx.strokeStyle = theme.rangeEdge;
                ctx.lineWidth = 2;
                ctx.beginPath();
                ctx.moveTo(startX + 0.5, 0);
                ctx.lineTo(startX + 0.5, height);
                ctx.moveTo(endX + 0.5, 0);
                ctx.lineTo(endX + 0.5, height);
                ctx.stroke();
            }

            if (playheadSec !== null) {
                const x = Math.max(startX, Math.min(endX, timeline.mediaToRatio(playheadSec) * width));
                ctx.strokeStyle = theme.playhead;
                ctx.lineWidth = 2;
                ctx.beginPath();
                ctx.moveTo(x + 0.5, 0);
                ctx.lineTo(x + 0.5, height);
                ctx.stroke();
            }
        }

        return {
            timeline,
            mediaDuration,
            width,
            height,
            startX,
            endX
        };
    }

    async function waitForMetadata(audio, timeoutMs = 3000) {
        if (!audio) return 0;
        if (Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;

        return new Promise((resolve) => {
            let done = false;
            const cleanup = () => {
                audio.removeEventListener('loadedmetadata', onMeta);
                audio.removeEventListener('durationchange', onMeta);
                audio.removeEventListener('error', onError);
            };
            const finish = (value) => {
                if (done) return;
                done = true;
                cleanup();
                resolve(Math.max(0, Number(value) || 0));
            };
            const onMeta = () => finish(audio.duration);
            const onError = () => finish(0);

            audio.addEventListener('loadedmetadata', onMeta, { once: true });
            audio.addEventListener('durationchange', onMeta, { once: true });
            audio.addEventListener('error', onError, { once: true });
            setTimeout(() => finish(audio.duration), timeoutMs);
        });
    }

    async function seekTo(audio, targetSec) {
        if (!audio) return;
        const safe = Math.max(0, Number(targetSec) || 0);
        if (!Number.isFinite(safe)) return;

        await new Promise((resolve) => {
            let done = false;
            const finish = () => {
                if (done) return;
                done = true;
                audio.removeEventListener('seeked', onSeeked);
                resolve();
            };
            const onSeeked = () => finish();
            audio.addEventListener('seeked', onSeeked, { once: true });
            try {
                audio.currentTime = safe;
            } catch (e) {
                finish();
                return;
            }
            setTimeout(finish, 1000);
        });
    }

    function startRafLoop(tick) {
        let rafId = 0;
        let running = true;
        const loop = () => {
            if (!running) return;
            tick();
            rafId = requestAnimationFrame(loop);
        };
        rafId = requestAnimationFrame(loop);
        return () => {
            running = false;
            if (rafId) cancelAnimationFrame(rafId);
        };
    }

    window.AudioWaveShared = {
        getWaveform,
        getTimeline,
        draw,
        formatClock,
        waitForMetadata,
        seekTo,
        startRafLoop
    };
})();
