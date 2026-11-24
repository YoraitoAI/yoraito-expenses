import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Fonts are bundled with the app (no network request), so it still works offline.
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import { AuthGate } from "./components/AuthGate";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthGate />
  </StrictMode>,
);
