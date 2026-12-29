import { SupportChat } from "./support-chat/SupportChat";
import { Shell } from "./shell";

export const metadata = { title: "GRiGO" };
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <Shell>
      {children}
      <SupportChat />
    </Shell>
  );
}
