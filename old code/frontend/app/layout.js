import "./globals.css";

export const metadata = { title: "TechNova", description: "AI-managed software platform" };

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
