import { ChartColumn, SearchX } from "lucide-react";
import { Link } from "react-router";

import { Card, EmptyState, PageHeader } from "../components/ui";

export function DashboardPage() {
  return (
    <>
      <PageHeader title="Dashboard" subtitle="Ticket volume, SLA and workload across the team." />
      <Card>
        <EmptyState icon={ChartColumn} title="Coming in Phase 3">
          Metrics appear here once the dashboard is built.
        </EmptyState>
      </Card>
    </>
  );
}

export function NotFoundPage() {
  return (
    <Card>
      <EmptyState icon={SearchX} title="Page not found">
        <Link to="/" className="font-medium text-brand-700 hover:underline">
          Back to home
        </Link>
      </EmptyState>
    </Card>
  );
}
