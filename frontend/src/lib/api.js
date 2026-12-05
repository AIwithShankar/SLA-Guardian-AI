import { supabase } from "./supabase";

const baseUrl = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export async function predictTicket(ticketId) {
  const { data: { session }, error: sessionError } = await supabase.auth.getSession();
  if (sessionError || !session?.access_token) throw new Error("Session expired. Please sign in again.");

  let response;
  try {
    response = await fetch(`${baseUrl}/api/v1/tickets/${encodeURIComponent(ticketId)}/predict`, {
      method: "POST",
      headers: { Authorization: `Bearer ${session.access_token}` },
    });
  } catch {
    throw new Error("Unable to connect to the backend. Please try again.");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof payload.detail === "string" ? payload.detail : `Prediction failed (HTTP ${response.status}).`;
    throw new Error(detail);
  }
  return payload;
}

export async function createTicket(ticket) {
  const { data: { session }, error: sessionError } = await supabase.auth.getSession();
  if (sessionError || !session?.access_token) {
    throw new Error("Your session has expired or is invalid. Please sign in again.");
  }

  let response;
  try {
    response = await fetch(`${baseUrl}/api/v1/tickets`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${session.access_token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(ticket),
    });
  } catch {
    throw new Error("Unable to connect to the backend. Check your connection and try again.");
  }

  let payload = {};
  try {
    payload = await response.json();
  } catch {
    // Error responses without a JSON body are handled using their HTTP status.
  }

  if (response.status === 201) return payload;

  if (response.status === 401) {
    throw new Error("Your session has expired or authentication is invalid. Please sign in again.");
  }
  if (response.status === 403) {
    throw new Error("You do not have permission to create tickets. Contact your administrator.");
  }
  if (response.status === 409) {
    throw new Error("A ticket with this External Ticket ID already exists.");
  }
  if (response.status === 422) {
    const detail = payload?.detail;
    if (typeof detail === "string") throw new Error(detail);
    if (Array.isArray(detail)) {
      const messages = detail.map(item => item?.msg).filter(Boolean);
      if (messages.length) throw new Error(messages.join(" "));
    }
    throw new Error("Ticket details are invalid, or no SLA policy is configured for this priority.");
  }
  if (response.status === 502 || response.status === 503) {
    throw new Error("The ticket service is temporarily unavailable. Please try again.");
  }

  throw new Error(`Ticket creation failed (HTTP ${response.status}). Please try again.`);
}
