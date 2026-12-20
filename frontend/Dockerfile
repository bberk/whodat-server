# Frontend image: compile the SPA with pnpm, then serve the static files with nginx.
#
# The API origin is baked in at build time because the browser (not the container) calls the
# backend. Pass it as a build arg; changing it requires rebuilding the image.
# The build stage tag is pinned deliberately so a floating tag cannot silently ship an older,
# vulnerable Node patch. Bump it together with Node security releases.
FROM node:26.15.1-alpine AS build

WORKDIR /app

RUN npm install --global pnpm@12.30.1

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .

ARG VITE_API_BASE_URL=http://localhost:8000
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN pnpm build

FROM nginx:1.30-alpine-slim AS runtime

# Client-side routes need index.html for paths nginx does not find on disk.
# Skip access logs for container-local loopback healthchecks so idle checks avoid disk writes.
RUN printf '%s\n' \
    'map $remote_addr $whodat_log {' \
    '    127.0.0.1 0;' \
    '    ::1 0;' \
    '    default 1;' \
    '}' \
    'server {' \
    '    listen 8080;' \
    '    server_name _;' \
    '    root /usr/share/nginx/html;' \
    '    index index.html;' \
    '    access_log /var/log/nginx/access.log main if=$whodat_log;' \
    '    location / {' \
    '        try_files $uri $uri/ /index.html;' \
    '    }' \
    '}' \
    > /etc/nginx/conf.d/default.conf

COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
