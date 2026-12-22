# CryptoQuant dashboard (React + Vite + Tailwind)

```bash
npm install
npm run dev       # http://localhost:5173, proxies /api and /delta to the backend (set VITE_API_BASE if elsewhere)
npm test          # vitest
npm run deploy    # builds and copies dist/ to ../dashboard, which the API serves
```
Users sign in with email + password (JWT). There is no shared dashboard token.
