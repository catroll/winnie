import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// The browser talks to the API through the same origin. In development Vite
// proxies these prefixes to the local API; in production a reverse proxy does
// the same job, so no CORS configuration is needed on the backend.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const apiTarget =
    process.env.VITE_API_PROXY_TARGET ||
    env.VITE_API_PROXY_TARGET ||
    'http://127.0.0.1:8000';
  // Vite rejects a request whose Host header it does not recognise (DNS
  // rebinding protection); localhost and bare IPs are always allowed. List the
  // hostnames this console is reached through. Override with
  // VITE_ALLOWED_HOSTS=a.example,b.example (shell environment or .env).
  const allowedHosts = (
    process.env.VITE_ALLOWED_HOSTS ||
    env.VITE_ALLOWED_HOSTS ||
    'eqr.hosts.d3v.cn'
  )
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean);

  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      allowedHosts,
      proxy: {
        '/api': { target: apiTarget, changeOrigin: true },
        '/healthz': { target: apiTarget, changeOrigin: true },
        '/readyz': { target: apiTarget, changeOrigin: true },
        '/routes': { target: apiTarget, changeOrigin: true },
      },
    },
    preview: {
      host: '127.0.0.1',
      port: 4173,
      strictPort: true,
    },
  };
});
