import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "./styles/tokens.css";
import "./styles/base.css";
import "./components/components.css";
import "./layout/layout.css";
import "./features/features.css";

import { App } from "./app/App";
import { applyThemePreference, readThemePreference } from "./lib/theme";

applyThemePreference(readThemePreference());

const container = document.getElementById("root");
if (!container) throw new Error("#root is missing from index.html");

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
