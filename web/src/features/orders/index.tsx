/**
 * Orders: order proposals from the champion's forecast (ARCHITECTURE §5 Orders; PRD FR-9, workflows
 * "Decide" and "Approve and export").
 */
import { Route, Routes } from "react-router";

import { NotFoundPage } from "../../app/NotFoundPage";
import { ProposalPage } from "./ProposalPage";
import { ProposalsPage } from "./ProposalsPage";

export default function OrdersFeature() {
  return (
    <Routes>
      <Route index element={<ProposalsPage />} />
      <Route path=":proposalId" element={<ProposalPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
