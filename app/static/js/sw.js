// app/static/js/sw.js

const CACHE_NAME = 'signage-cache-v3';
const STATIC_ASSETS = [
    '/static/js/player.js',
    '/static/css/style.css',
    // We cache the CDN socket lib so it works if internet cuts out after first load
    'https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.js'
];

// 1. Install Event: Cache the "App Shell"
self.addEventListener('install', event => {
    console.log('[SW] Installing...');
    event.waitUntil(
        caches.open(CACHE_NAME).then(cache => {
            return cache.addAll(STATIC_ASSETS);
        })
    );
    self.skipWaiting();
});

// 2. Activate Event: Clean up old caches
self.addEventListener('activate', event => {
    console.log('[SW] Activating...');
    event.waitUntil(
        caches.keys().then(keys => {
            return Promise.all(
                keys.map(key => {
                    if (key !== CACHE_NAME) return caches.delete(key);
                })
            );
        })
    );
    self.clients.claim();
});

// 3. Message Event: Aggressively cache playlist content
self.addEventListener('message', event => {
    if (event.data.type === 'CACHE_ASSETS') {
        const urls = event.data.urls;
        caches.open(CACHE_NAME).then(cache => {
            console.log("[SW] 💾 Caching new assets:", urls.length);
            // We use addAll. If one fails, the whole promise fails, 
            // but usually this is fine for a playlist. 
            // For robustness, you could map them individually.
            cache.addAll(urls).catch(err => console.warn("[SW] Cache Error:", err));
        });
    }
});

// 4. Fetch Event: Network First, Fallback to Cache
self.addEventListener('fetch', event => {
    // Only handle GET requests
    if (event.request.method !== 'GET') return;
    
    // Skip non-http (like chrome-extension://)
    if (!event.request.url.startsWith('http')) return;

    event.respondWith(
        fetch(event.request)
            .then(networkResponse => {
                // If network works, return it
                return networkResponse;
            })
            .catch(() => {
                // If network fails, look in cache
                return caches.match(event.request)
                    .then(cachedResponse => {
                        if (cachedResponse) {
                            return cachedResponse;
                        }
                        // If not in cache and not on network, we are in trouble.
                        // You could return a fallback image here if you wanted.
                        console.log("[SW] ❌ Missing from cache:", event.request.url);
                    });
            })
    );
});
