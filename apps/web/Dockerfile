FROM node:24-alpine AS build
WORKDIR /web
COPY package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY smart-home.inc /etc/nginx/smart-home.inc
COPY lan.conf.template /etc/nginx/lan/lan.conf.template
COPY mac.conf.template /etc/nginx/mac/mac.conf.template
COPY --from=build /web/dist/ /usr/share/nginx/html/
EXPOSE 8080
