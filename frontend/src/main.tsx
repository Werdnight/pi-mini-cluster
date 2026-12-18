import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import axios from "axios";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./styles.css";

/**
 * Сгенерированный orval-клиент использует axios; по умолчанию он возвращает
 * AxiosResponse. Снимаем обёртку на уровне HTTP-клиента, чтобы хуки отдавали
 * сразу полезную нагрузку API.
 */
axios.interceptors.response.use((response) => response.data);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchInterval: 3000, retry: 1, staleTime: 1000 },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
