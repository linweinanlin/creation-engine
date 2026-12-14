import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "造物引擎",
  description: "公司内部智能商业设计平台",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}

