import { BrowserRouter, Route, Routes } from 'react-router-dom';
import Layout from './components/Layout';
import { ROUTES } from './lib/routes';
import UploadPage from './pages/UploadPage';
import ResultPage from './pages/ResultPage';
import HistoryPage from './pages/HistoryPage';
import WikiPage from './pages/WikiPage';
import WikiArticlePage from './pages/WikiArticlePage';
import CheatsheetPage from './pages/CheatsheetPage';
import StyleguidePage from './pages/StyleguidePage';
import NotFoundPage from './pages/NotFoundPage';

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path={ROUTES.UPLOAD} element={<UploadPage />} />
          <Route path={ROUTES.RESULT} element={<ResultPage />} />
          <Route path={ROUTES.HISTORY} element={<HistoryPage />} />
          <Route path={ROUTES.WIKI} element={<WikiPage />} />
          <Route path={ROUTES.WIKI_ARTICLE} element={<WikiArticlePage />} />
          <Route path={ROUTES.CHEATSHEET} element={<CheatsheetPage />} />
          <Route path={ROUTES.STYLEGUIDE} element={<StyleguidePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
