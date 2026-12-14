FROM node:24-alpine AS build
RUN corepack enable
WORKDIR /workspace
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/package.json
COPY packages/contracts/package.json packages/contracts/package.json
RUN pnpm install --frozen-lockfile
COPY apps/web apps/web
COPY packages/contracts packages/contracts
RUN pnpm --filter @creation-engine/web build

FROM node:24-alpine AS runtime
RUN corepack enable
WORKDIR /workspace
COPY --from=build /workspace ./
EXPOSE 3000
CMD ["pnpm", "--filter", "@creation-engine/web", "start"]

