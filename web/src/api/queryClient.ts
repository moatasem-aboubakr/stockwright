import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";

import { emitAuthEvent } from "./authEvents";
import { ApiError } from "./errors";

const MAX_RETRIES = 2;

/** Retry only what can succeed on retry: transport failures, outages and 5xx (never 4xx). */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_RETRIES || !(error instanceof ApiError)) return false;
  if (error.kind === "network" || error.kind === "server") return true;
  return error.kind === "unavailable" && error.code !== "billing_unavailable";
}

function routeAuthErrors(error: unknown): void {
  if (!(error instanceof ApiError)) return;
  if (error.kind === "unauthenticated") emitAuthEvent("unauthenticated");
  else if (error.kind === "mfa_required") emitAuthEvent("mfa_required");
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({ onError: routeAuthErrors }),
    mutationCache: new MutationCache({ onError: routeAuthErrors }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: shouldRetry,
        refetchOnWindowFocus: true,
      },
      mutations: {
        retry: false,
      },
    },
  });
}
