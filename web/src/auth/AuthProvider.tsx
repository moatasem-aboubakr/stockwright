import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { onAuthEvent } from "../api/authEvents";
import { api, unwrapVoid } from "../api/client";
import { setCsrfToken } from "../api/csrf";
import { isApiError } from "../api/errors";
import { queryKeys } from "../api/queryKeys";
import {
  AuthContext,
  type AuthContextValue,
  type AuthSnapshot,
  type SignedOutReason,
} from "./AuthContext";
import { fetchSession } from "./session";

interface Waiter {
  target: number;
  resolve: () => void;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [signedOutReason, setSignedOutReason] = useState<SignedOutReason>(null);
  const query = useQuery({
    queryKey: queryKeys.me,
    queryFn: fetchSession,
    staleTime: 5 * 60_000,
  });

  /*
   * Query observers are notified asynchronously, so right after a session change the tree may still
   * render the old state. Callers that navigate after `refresh()` or `forget()` (sign-in, creating an
   * organisation, signing out) wait until the new session state has been rendered; otherwise route
   * guards would act on the stale state and bounce the user.
   */
  const renderedAt = useRef(0);
  const waiters = useRef<Waiter[]>([]);
  useEffect(() => {
    renderedAt.current = query.dataUpdatedAt;
    const ready = waiters.current.filter((w) => w.target <= query.dataUpdatedAt);
    waiters.current = waiters.current.filter((w) => w.target > query.dataUpdatedAt);
    for (const waiter of ready) waiter.resolve();
  }, [query.dataUpdatedAt]);

  const untilRendered = useCallback((): Promise<void> => {
    const target = queryClient.getQueryState(queryKeys.me)?.dataUpdatedAt ?? 0;
    if (renderedAt.current >= target) return Promise.resolve();
    return new Promise((resolve) => {
      waiters.current.push({ target, resolve });
    });
  }, [queryClient]);

  const forget = useCallback(
    (reason: SignedOutReason) => {
      setCsrfToken(null);
      setSignedOutReason(reason);
      // Drop every cached response of the old session, but keep the /auth/me entry its observers watch.
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== queryKeys.me[0] });
      queryClient.setQueryData<AuthSnapshot>(queryKeys.me, { kind: "anonymous" });
      return untilRendered();
    },
    [queryClient, untilRendered],
  );

  useEffect(
    () =>
      onAuthEvent((event) => {
        if (event === "unauthenticated") void forget("expired");
        else queryClient.setQueryData<AuthSnapshot>(queryKeys.me, { kind: "mfa_pending" });
      }),
    [forget, queryClient],
  );

  const refresh = useCallback(async () => {
    const snapshot = await queryClient.query({
      queryKey: queryKeys.me,
      queryFn: fetchSession,
      staleTime: 0,
    });
    if (snapshot.kind === "authenticated") setSignedOutReason(null);
    await untilRendered();
    return snapshot;
  }, [queryClient, untilRendered]);

  const signOut = useCallback(async () => {
    try {
      await unwrapVoid(api.POST("/api/v1/auth/logout"));
    } catch (error) {
      // An already-ended session is the outcome we wanted; anything else is reported to the caller.
      if (!isApiError(error) || error.status !== 401) throw error;
    }
    await forget("signed_out");
  }, [forget]);

  const value = useMemo<AuthContextValue>(() => {
    const snapshot = query.data;
    let status: AuthContextValue["status"];
    if (snapshot) status = snapshot.kind;
    else if (query.isError) status = "error";
    else status = "loading";
    return {
      status,
      me: snapshot?.kind === "authenticated" ? snapshot.me : null,
      error: snapshot ? null : query.error,
      signedOutReason,
      refresh,
      signOut,
      forget,
    };
  }, [query.data, query.isError, query.error, signedOutReason, refresh, signOut, forget]);

  return <AuthContext value={value}>{children}</AuthContext>;
}
