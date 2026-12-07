import { Navigate, createBrowserRouter, type RouteObject } from "react-router";

import { AcceptInvitationPage } from "../features/auth/AcceptInvitationPage";
import { ForgotPasswordPage } from "../features/auth/ForgotPasswordPage";
import { MfaChallengePage } from "../features/auth/MfaChallengePage";
import { ResetPasswordPage } from "../features/auth/ResetPasswordPage";
import { SignInPage } from "../features/auth/SignInPage";
import { SignUpPage } from "../features/auth/SignUpPage";
import { VerifyEmailPage } from "../features/auth/VerifyEmailPage";
import { CreateOrgPage } from "../features/orgs/CreateOrgPage";
import { OrgListPage } from "../features/orgs/OrgListPage";
import { AppShell } from "../layout/AppShell";
import { RequireAuth, PublicOnly } from "./guards";
import { HomeRedirect } from "./HomeRedirect";
import { NotFoundPage } from "./NotFoundPage";
import { OrgIndex, OrgLayout } from "./OrgLayout";
import { RouteError } from "./RouteError";
import { Root } from "./Root";
import {
  ACCOUNT_SETTINGS_ROUTES,
  ORG_SETTINGS_ROUTES,
  availableProductRoutes,
  type AvailableProductRoute,
  type SettingsRoute,
} from "./routes";

function lazyRoute(route: SettingsRoute | AvailableProductRoute) {
  return async () => {
    const module = await route.load();
    return { Component: module.default };
  };
}

export function buildRoutes(): RouteObject[] {
  return [
    {
      element: <Root />,
      errorElement: <RouteError />,
      children: [
        {
          element: <PublicOnly />,
          children: [
            { path: "sign-in", element: <SignInPage /> },
            { path: "sign-up", element: <SignUpPage /> },
          ],
        },
        { path: "verify-email", element: <VerifyEmailPage /> },
        { path: "forgot-password", element: <ForgotPasswordPage /> },
        { path: "reset-password", element: <ResetPasswordPage /> },
        { path: "mfa", element: <MfaChallengePage /> },
        { path: "invitations/accept", element: <AcceptInvitationPage /> },
        {
          element: <RequireAuth />,
          children: [
            { index: true, element: <HomeRedirect /> },
            {
              path: "orgs",
              element: <AppShell nav="none" />,
              children: [
                { index: true, element: <OrgListPage /> },
                { path: "new", element: <CreateOrgPage /> },
              ],
            },
            {
              path: "orgs/:orgId",
              element: <OrgLayout />,
              children: [
                { index: true, element: <OrgIndex /> },
                ...availableProductRoutes().map((route) => ({
                  path: `${route.path}/*`,
                  lazy: lazyRoute(route),
                })),
                {
                  path: "settings",
                  children: [
                    { index: true, element: <Navigate to="organisation" replace /> },
                    ...ORG_SETTINGS_ROUTES.map((route) => ({
                      path: route.path,
                      lazy: lazyRoute(route),
                    })),
                  ],
                },
                { path: "*", element: <NotFoundPage /> },
              ],
            },
            {
              path: "settings",
              element: <AppShell nav="account" />,
              children: [
                { index: true, element: <Navigate to="security" replace /> },
                ...ACCOUNT_SETTINGS_ROUTES.map((route) => ({
                  path: route.path,
                  lazy: lazyRoute(route),
                })),
              ],
            },
            {
              path: "*",
              element: (
                <AppShell nav="none">
                  <NotFoundPage />
                </AppShell>
              ),
            },
          ],
        },
      ],
    },
  ];
}

export function createAppRouter() {
  return createBrowserRouter(buildRoutes());
}
