import axios from "axios";
const api = axios.create({
  baseURL: "/api/",
  headers: { "X-Agent-Desk": "1" },
  timeout: 20000,
});
api.interceptors.response.use(
  (r) => r.data,
  (e) => {
    if (e.response?.status === 401)
      window.dispatchEvent(new Event("unauthorized"));
    e.message =
      !e.response
        ? "Cannot reach the service right now. Check that the backend is running, then retry."
        : e.response.status >= 500
        ? "The service could not complete this request. Check the backend terminal, then retry."
        :
      e.response?.status === 409 && (!e.response?.data?.error || e.response.data.error === "Conflict")
        ? "Changed or blocked by policy. Refresh and review again."
        : e.response?.data?.error || e.message;
    return Promise.reject(e);
  },
);
export default api;
export const resource = (root) => ({
  get: (path = "", params = {}, signal) =>
    api.get(root + path, { params, signal }),
  post: (data, path = "", options = {}) => api.post(root + path, data, options),
  patch: (data, path = "") => api.patch(root + path, data),
  remove: (path) => api.delete(root + path),
});
