import { Policy } from "../policy";
import { terms } from "../policy-text";

export const metadata = {
  title: terms.title + " 검토용 초안 | GRiGO",
  robots: { index: false },
};
export default function TermsPage() {
  return <Policy current="terms" text={terms} />;
}
