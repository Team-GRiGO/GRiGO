import { Policy } from "../policy";
import { privacy } from "../policy-text";

export const metadata = {
  title: privacy.title + " 검토용 초안 | GRiGO",
  robots: { index: false },
};
export default function PrivacyPage() {
  return <Policy current="privacy" text={privacy} />;
}
