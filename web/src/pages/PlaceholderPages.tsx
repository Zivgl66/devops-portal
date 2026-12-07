import { SearchX } from "lucide-react";
import { Link } from "react-router";

import { Card, EmptyState } from "../components/ui";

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
