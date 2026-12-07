/**
 * Models: the registry with gated promotion and rollback, and live coverage monitoring with the weekly
 * cycle (ARCHITECTURE §5 Models and Monitoring; PRD FR-7, FR-10).
 */
import { Route, Routes } from "react-router";

import { NotFoundPage } from "../../app/NotFoundPage";
import { MonitoringPage } from "./MonitoringPage";
import { RegistryPage } from "./RegistryPage";

export default function ModelsFeature() {
  return (
    <Routes>
      <Route index element={<RegistryPage />} />
      <Route path="monitoring" element={<MonitoringPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
