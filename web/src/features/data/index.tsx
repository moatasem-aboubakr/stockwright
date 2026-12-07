/**
 * Data: uploads and their validation reports, the catalogue with per-SKU detail, and supply settings
 * (ARCHITECTURE §5 Data; PRD FR-4, FR-5).
 */
import { Route, Routes } from "react-router";

import { NotFoundPage } from "../../app/NotFoundPage";
import { CatalogPage } from "./CatalogPage";
import { SkuPage } from "./SkuPage";
import { SupplyPage } from "./SupplyPage";
import { UploadDetailPage } from "./UploadDetailPage";
import { UploadsPage } from "./UploadsPage";

export default function DataFeature() {
  return (
    <Routes>
      <Route index element={<UploadsPage />} />
      <Route path="uploads/:uploadId" element={<UploadDetailPage />} />
      <Route path="catalog" element={<CatalogPage />} />
      <Route path="catalog/:sku" element={<SkuPage />} />
      <Route path="supply" element={<SupplyPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
