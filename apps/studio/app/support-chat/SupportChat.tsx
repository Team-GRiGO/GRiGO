"use client";

import { useSyncExternalStore } from "react";
import { control } from "../api";
import { createSupportChatSender, SupportChatWidget } from "./index";

const send = createSupportChatSender({ baseUrl: control() });

function subscribe(update: () => void) {
  window.addEventListener("hashchange", update);
  return () => window.removeEventListener("hashchange", update);
}

function visible() {
  return location.pathname === "/" && ["", "#login"].includes(location.hash);
}

export function SupportChat() {
  const show = useSyncExternalStore(subscribe, visible, () => false);
  return show ? <SupportChatWidget onSendMessage={send} /> : null;
}
