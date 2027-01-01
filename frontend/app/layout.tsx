import type { Metadata } from "next";
import "./style.css";

export const metadata: Metadata = { title: "KnowledgeBase AI", description: "Your organization's cited knowledge assistant" };
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="en"><body>{children}</body></html>; }
