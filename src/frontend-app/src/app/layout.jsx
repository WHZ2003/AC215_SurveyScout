import "./globals.css";

export const metadata = {
  title: "SurveyScout",
  description: "A coverage-tracked literature-review harness over an arXiv library",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <a href="/" className="brand">SurveyScout</a>
          <span className="tagline">coverage-tracked literature reviews</span>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
