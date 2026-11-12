# frontend-app: Next.js, port 3000. Three stages; only the last ships (L04 multi-stage builds).
#   docker build --build-arg NEXT_PUBLIC_API_URL=http://localhost:9000 -t surveyscout-frontend src/frontend-app

# 1. Dependencies, exactly as package-lock.json says; reused until it changes
FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

# 2. The production build. NEXT_PUBLIC_* values are fixed at build time, so the API URL is an ARG
FROM node:20-alpine AS build
WORKDIR /app
ARG NEXT_PUBLIC_API_URL=http://localhost:9000
ARG API_INTERNAL_URL=
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    API_INTERNAL_URL=$API_INTERNAL_URL \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

# 3. The runtime: the standalone server and the static files, run as the image's non-root user
FROM node:20-alpine AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
USER 1000:1000
EXPOSE 3000
CMD ["node", "server.js"]
