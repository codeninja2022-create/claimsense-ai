FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Deployed builds pass these with --build-arg. An ARG with no value is not set, so a local .env.local still applies
# (do not turn these into ENV: an empty ENV would override it). All are public identifiers, not secrets.
ARG VITE_ENTRA_TENANT_ID
ARG VITE_ENTRA_WEB_CLIENT_ID
ARG VITE_ENTRA_API_CLIENT_ID
ARG VITE_ENTRA_API_SCOPE
ARG VITE_REDIRECT_URI
ARG VITE_API_URL
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /web/dist /usr/share/nginx/html
