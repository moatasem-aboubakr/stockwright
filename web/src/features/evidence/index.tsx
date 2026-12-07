/**
 * Evidence: backtests and their reports (ARCHITECTURE §5 Backtests; PRD FR-6, workflow "Prove").
 */
import { Link, Route, Routes, useParams } from "react-router";

import { NotFoundPage } from "../../app/NotFoundPage";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Icon } from "../../components/Icon";
import { DateTime } from "../../components/DateTime";
import { ProductHeader } from "../product/common";
import { EvidencePage, SECTION } from "./EvidencePage";
import { BacktestReport, useBacktest } from "./Report";
import { SkuDrilldown } from "./SkuDrilldown";

function ReportPage() {
  const { backtestId = "" } = useParams();
  const { org } = useOrg();
  const backtest = useBacktest(backtestId);
  return (
    <div className="sw-stack sw-stack--lg">
      <Link to={productPath(org.id, "evidence")} className="sw-inline sw-inline--tight">
        <Icon name="chevronLeft" /> Evidence
      </Link>
      <ProductHeader
        title="Backtest report"
        section={SECTION}
        description={
          backtest.data ? (
            <>
              Started <DateTime value={backtest.data.created_at} />
            </>
          ) : undefined
        }
      />
      <BacktestReport backtestId={backtestId} />
    </div>
  );
}

export default function EvidenceFeature() {
  return (
    <Routes>
      <Route index element={<EvidencePage />} />
      <Route path=":backtestId" element={<ReportPage />} />
      <Route path=":backtestId/skus/:sku" element={<SkuDrilldown />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
