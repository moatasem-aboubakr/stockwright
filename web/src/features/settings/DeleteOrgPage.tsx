import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Panel } from "../../components/Page";
import { useToast } from "../../components/ToastContext";
import { RequireCapability, SettingsHeader } from "./common";

export default function DeleteOrgPage() {
  return (
    <div className="sw-stack sw-stack--lg">
      <SettingsHeader title="Delete organisation" />
      <RequireCapability capability="deleteOrg" what="delete the organisation">
        <DeletePanel />
      </RequireCapability>
    </div>
  );
}

function DeletePanel() {
  const { org } = useOrg();
  const auth = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [confirming, setConfirming] = useState(false);

  return (
    <Panel tone="danger" title={`Delete ${org.name}`}>
      <div className="sw-stack">
        <p>Deleting the organisation:</p>
        <ul className="sw-list">
          <li>removes access for every member and revokes all API keys immediately;</li>
          <li>
            permanently deletes its uploads, forecasts, models, order proposals and exports shortly
            afterwards;
          </li>
          <li>cancels a paid subscription, if there is one.</li>
        </ul>
        <p>
          This can&apos;t be undone. Consider a{" "}
          <Link to={`/orgs/${org.id}/settings/export`}>data export</Link> first.
        </p>
        <div>
          <Button variant="danger" onClick={() => setConfirming(true)}>
            Delete organisation
          </Button>
        </div>
      </div>
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        title={`Delete ${org.name} permanently?`}
        confirmLabel="Delete organisation"
        confirmText={org.slug}
        onConfirm={async () => {
          await unwrap(
            api.DELETE("/api/v1/orgs/{org_id}", {
              params: { path: { org_id: org.id } },
              body: { confirm_slug: org.slug },
            }),
          );
          await navigate("/orgs", { replace: true });
          await auth.refresh();
          toast.show({
            tone: "success",
            title: `${org.name} is being deleted`,
            description: "Members have lost access; its data is removed in the background.",
          });
        }}
      >
        <p>All of its data will be deleted. Members and API keys lose access immediately.</p>
      </ConfirmDialog>
    </Panel>
  );
}
