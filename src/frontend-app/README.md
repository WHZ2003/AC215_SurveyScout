# frontend-app

The SurveyScout web app (Next.js, as in the course's cheese app). Three screens from the MS1
wireframe:

| Route | What it shows |
|---|---|
| `/` | start a review; search the library and see the retrieved RAG context; recent reviews |
| `/runs/<id>` | the live run: subtopic coverage bars, accepted papers, the event log, the budget |
| `/runs/<id>` when done | the report with linked citations; export as Markdown or BibTeX |

The browser calls the api-service at `NEXT_PUBLIC_API_URL` (default `http://localhost:9000`).
Next.js fixes `NEXT_PUBLIC_*` values at build time, so `docker-compose.yml` passes it as a build
argument.

## Run

With everything else, from the repository root: `make run`, then open http://localhost:3000.

Unit tests (Vitest and React Testing Library in jsdom; the API is replaced by a fake, so
nothing else needs to run):

```bash
cd src/frontend-app
npm ci
npm test             # 40 tests: src/__tests__/
npm run coverage     # with the coverage table; fails below 85% of lines
```

For development with hot reload:

```bash
cd src/frontend-app
sh docker-shell.sh
npm install
npm run dev
```
