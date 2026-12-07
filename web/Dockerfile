FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Unprivileged nginx (listens on 8080, runs as non-root): fits restricted k8s namespaces.
FROM nginxinc/nginx-unprivileged:stable-alpine
# The official image renders /etc/nginx/templates/*.template with envsubst at startup.
ENV API_UPSTREAM=http://api:8000
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
