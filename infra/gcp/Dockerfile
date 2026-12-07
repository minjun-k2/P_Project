FROM node:24-alpine AS admin-build
WORKDIR /app
ENV VITE_USE_MOCK=0 NODE_OPTIONS=--max-old-space-size=512
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
# Explicit copies exclude .env files, backend secrets and local build results.
COPY tsconfig.json vite.config.ts index.html ./
COPY src/ ./src/
RUN npm run build

FROM nginx:stable-alpine
RUN rm /etc/nginx/conf.d/default.conf
COPY --from=admin-build /app/dist/ /usr/share/nginx/html/
# Official entrypoint renders the read-only templates mounted by production Compose.
