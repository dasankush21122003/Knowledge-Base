"use client";
import { FormEvent, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type Doc = { id: string; name: string; status: string; chunks: number };
type PendingEmail = { draft_id: string; to: string; subject: string; body: string };
type Source = { document: string; page: number | null; text: string; url?: string; pending_email?: PendingEmail; email_sent?: boolean; draft_id?: string };
type Message = { role: "user" | "assistant"; content: string; sources?: Source[]; pendingEmail?: PendingEmail; emailSent?: boolean };
type Conversation = { id: string; title: string; created_at: string };
type GmailStatus = { configured: boolean; connected: boolean; email: string | null };
type LinkedInStatus = { configured: boolean; connected: boolean; name: string | null; email: string | null };
type SpeechResult = { isFinal: boolean; [index: number]: { transcript: string } };
type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: { resultIndex: number; results: SpeechResult[] }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
declare global {
  interface Window {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    google?: {
      accounts: {
        id: {
          initialize: (options: { client_id: string; callback: (response: { credential: string }) => void }) => void;
          renderButton: (element: HTMLElement, options: Record<string, string>) => void;
        };
      };
    };
  }
}
const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function apiHeaders(tenantId: string, authMode: "demo" | "oidc", extra: Record<string, string> = {}) {
  const token = typeof window === "undefined" ? "" : sessionStorage.getItem("kb-access-token") || "";
  return { ...(authMode === "demo" ? { "X-Tenant-ID": tenantId } : {}), ...(token ? { Authorization: `Bearer ${token}` } : {}), ...extra };
}

function cleanMarkdown(text: string) {
  return text
    .replace(/<br\s*\/?\s*>/gi, "\n\n")
    .replace(/^\s*\|\s*(From|To|Date|Subject|Body)\s*\|\s*([^\r\n]*?)\s*\|?\s*$/gim, (_line, label: string, value: string) => `**${label}:** ${value.trim()}`)
    .replace(/\*\*\s*\*\*/g, "")
    .replace(/__\s*__/g, "")
    .replace(/(?:\s|\n)*(?:\*\*|__|\*|_)\s*$/g, "")
    .trim();
}

export default function Home() {
  const welcomeHeadline = "What would you like to know? Let’s find out together.";
  const [typedHeadline, setTypedHeadline] = useState("");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [gmailStatus, setGmailStatus] = useState<GmailStatus>({ configured: false, connected: false, email: null });
  const [linkedinStatus, setLinkedinStatus] = useState<LinkedInStatus>({ configured: false, connected: false, name: null, email: null });
  const [webSearchAvailable, setWebSearchAvailable] = useState(false);
  const [webSearchEnabled, setWebSearchEnabled] = useState(false);
  const [wallpaper, setWallpaper] = useState<string | null>(null);
  const [gmailBusy, setGmailBusy] = useState(false);
  const [linkedinBusy, setLinkedinBusy] = useState(false);
  const [sendingDraftId, setSendingDraftId] = useState("");
  const [gmailSetupOpen, setGmailSetupOpen] = useState(false);
  const [linkedinSetupOpen, setLinkedinSetupOpen] = useState(false);
  const [webSetupOpen, setWebSetupOpen] = useState(false);
  const [authMode, setAuthMode] = useState<"demo" | "oidc">("demo");
  const [authReady, setAuthReady] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [authClientId, setAuthClientId] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState("");
  const [dictating, setDictating] = useState(false);
  const [voiceReplies, setVoiceReplies] = useState(false);
  const [speechPlaying, setSpeechPlaying] = useState(false);
  const [userLocation, setUserLocation] = useState<{ latitude: number; longitude: number } | null>(null);
  const [locationBusy, setLocationBusy] = useState(false);
  const [answerStyle, setAnswerStyle] = useState<"concise" | "balanced" | "detailed">("balanced");
  const [busy, setBusy] = useState(false);
  const [agentStatus, setAgentStatus] = useState("");
  const [uploading, setUploading] = useState(false);
  const [tenantName, setTenantName] = useState("demo");
  const [error, setError] = useState("");
  const [conversation, setConversation] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const speechRecognition = useRef<SpeechRecognitionLike | null>(null);
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setTypedHeadline(welcomeHeadline);
      return;
    }
    let index = 0;
    let deleting = false;
    let pause = 0;
    const timer = window.setInterval(() => {
      if (pause > 0) { pause -= 1; return; }
      if (!deleting && index === welcomeHeadline.length) { deleting = true; pause = 13; return; }
      if (deleting && index === 0) { deleting = false; pause = 3; return; }
      index += deleting ? -1 : 1;
      setTypedHeadline(welcomeHeadline.slice(0, index));
    }, 75);
    return () => window.clearInterval(timer);
  }, []);
  async function loadDocs() {
    const res = await fetch(`${API}/api/v1/documents`, { headers: apiHeaders(tenantName, authMode) });
    if (res.ok) setDocs(await res.json());
  }
  async function loadConversations() {
    const res = await fetch(`${API}/api/v1/conversations`, { headers: apiHeaders(tenantName, authMode) });
    if (res.ok) setConversations(await res.json());
  }
  async function loadGmailStatus() {
    const res = await fetch(`${API}/api/v1/connectors/gmail/status`, { headers: apiHeaders(tenantName, authMode) });
    if (res.ok) setGmailStatus(await res.json());
  }
  async function loadLinkedinStatus() {
    const res = await fetch(`${API}/api/v1/connectors/linkedin/status`, { headers: apiHeaders(tenantName, authMode) });
    if (res.ok) setLinkedinStatus(await res.json());
  }
  async function loadWebSearchStatus() {
    const res = await fetch(`${API}/api/v1/web-search/status`, { headers: apiHeaders(tenantName, authMode) });
    if (res.ok) setWebSearchAvailable(Boolean((await res.json()).configured));
  }
  async function loadAuthMode() {
    const res = await fetch(`${API}/api/v1/auth/config`);
    if (!res.ok) { setError("Could not load sign-in settings. Check the API connection."); setAuthReady(true); return; }
    const config = await res.json();
    const mode = config.mode === "oidc" ? "oidc" : "demo";
    setAuthMode(mode);
    setAuthClientId(typeof config.client_id === "string" ? config.client_id : "");
    const token = sessionStorage.getItem("kb-access-token") || "";
    if (mode === "oidc" && token) {
      const identity = await fetch(`${API}/api/v1/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
      if (identity.ok) {
        setTenantName((await identity.json()).tenant_id);
        setAuthenticated(true);
      } else {
        sessionStorage.removeItem("kb-access-token");
        setAuthenticated(false);
      }
    } else {
      setAuthenticated(mode === "demo");
    }
    setAuthReady(true);
  }
  async function completeGoogleSignIn(token: string) {
    try {
      const res = await fetch(`${API}/api/v1/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        const detail = typeof body.detail === "string" ? body.detail : "";
        const message = detail.includes("InvalidAudienceError")
          ? "Google token audience does not match OIDC_AUDIENCE. Check that the sign-in button and API use the same Google Web client ID."
          : detail.includes("InvalidIssuerError")
            ? "Google token issuer does not match OIDC_ISSUER. Set it to https://accounts.google.com."
            : detail.includes("ExpiredSignatureError")
              ? "Google sign-in expired. Try signing in again."
              : detail.includes("verification failed") || detail.includes("invalid or expired")
                ? `Google token verification failed${detail.match(/\(([A-Za-z0-9_]+)\)/)?.[1] ? ` (${detail.match(/\(([A-Za-z0-9_]+)\)/)?.[1]})` : ""}. Check the Google client ID, issuer, and JWKS settings, then try again.`
                : detail || "Google sign-in could not be verified. Check the OAuth client ID and OIDC settings.";
        setError(message);
        return;
      }
      const identity = await res.json();
      sessionStorage.setItem("kb-access-token", token);
      setTenantName(identity.tenant_id);
      setAuthenticated(true);
      setError("");
    } catch {
      setError("Could not reach the API to complete sign-in. Check the API address and CORS settings.");
    }
  }
  function signOut() {
    sessionStorage.removeItem("kb-access-token");
    setAuthenticated(false);
    setTenantName("demo");
    setConversations([]);
    setDocs([]);
    setMessages([]);
    setConversation(null);
  }
  useEffect(() => {
    const savedTenant = localStorage.getItem("kb-tenant");
    if (savedTenant && /^[A-Za-z0-9_-]{1,100}$/.test(savedTenant)) setTenantName(savedTenant);
    setWallpaper(localStorage.getItem("kb-chat-wallpaper"));
  }, []);
  useEffect(() => { void loadAuthMode(); }, []);
  useEffect(() => {
    if (!authReady || !authenticated) return;
    void loadDocs(); void loadConversations(); void loadGmailStatus(); void loadLinkedinStatus(); void loadWebSearchStatus();
  }, [tenantName, authMode, authReady, authenticated]);
  useEffect(() => {
    if (!authReady || authMode !== "oidc" || !authClientId || authenticated) return;
    const mountButton = () => {
      const mount = document.getElementById("google-signin-button");
      if (!mount || !window.google) return false;
      window.google.accounts.id.initialize({ client_id: authClientId, callback: response => void completeGoogleSignIn(response.credential) });
      window.google.accounts.id.renderButton(mount, { theme: "outline", size: "large", shape: "pill", text: "signin_with", width: "280" });
      return true;
    };
    if (mountButton()) return;
    const existing = document.querySelector<HTMLScriptElement>('script[src="https://accounts.google.com/gsi/client"]');
    const script = existing || document.createElement("script");
    if (!existing) { script.src = "https://accounts.google.com/gsi/client"; script.async = true; script.defer = true; document.head.appendChild(script); }
    script.addEventListener("load", mountButton, { once: true });
    return () => script.removeEventListener("load", mountButton);
  }, [authReady, authMode, authClientId, authenticated]);
  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("gmail");
    const linkedinResult = url.searchParams.get("linkedin");
    if (!result && !linkedinResult) return;
    const callbackTenant = url.searchParams.get("tenant");
    if (callbackTenant && /^[A-Za-z0-9_-]{1,100}$/.test(callbackTenant)) {
      localStorage.setItem("kb-tenant", callbackTenant);
      setTenantName(callbackTenant);
    }
    if (result === "denied") setError("Gmail connection was cancelled.");
    if (result === "error") setError("Gmail could not connect. Check OAuth settings and try again.");
    if (linkedinResult === "denied") setError("LinkedIn connection was cancelled.");
    if (linkedinResult === "error") setError("LinkedIn could not connect. Check LinkedIn OAuth settings and try again.");
    url.searchParams.delete("gmail");
    url.searchParams.delete("tenant");
    url.searchParams.delete("linkedin");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    void loadGmailStatus();
    void loadLinkedinStatus();
  }, []);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);
  async function upload(file?: File) {
    if (!file) return;
    setUploading(true); setError("");
    try {
      const form = new FormData(); form.append("file", file);
      const res = await fetch(`${API}/api/v1/documents`, { method: "POST", headers: apiHeaders(tenantName, authMode), body: form });
      const data = await res.json(); if (!res.ok) throw new Error(data.detail || "Upload failed");
      await loadDocs();
    } catch (e) { setError(e instanceof Error ? e.message : "Upload failed"); }
    finally { setUploading(false); }
  }
  function setChatWallpaper(file?: File) {
    if (!file) return;
    setError("");
    if (!file.type.startsWith("image/")) { setError("Choose an image file for the chat wallpaper."); return; }
    if (file.size > 20 * 1024 * 1024) { setError("Choose an image smaller than 20 MB."); return; }
    const objectUrl = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      const scale = Math.min(1, 1800 / image.width, 1400 / image.height);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(image.width * scale));
      canvas.height = Math.max(1, Math.round(image.height * scale));
      const context = canvas.getContext("2d");
      if (!context) { URL.revokeObjectURL(objectUrl); setError("This image could not be loaded as a wallpaper."); return; }
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const optimized = canvas.toDataURL("image/jpeg", 0.78);
      try {
        localStorage.setItem("kb-chat-wallpaper", optimized);
        setWallpaper(optimized);
      } catch {
        setError("This image could not be saved in this browser. Try a smaller image.");
      }
      URL.revokeObjectURL(objectUrl);
    };
    image.onerror = () => { URL.revokeObjectURL(objectUrl); setError("This image could not be loaded as a wallpaper."); };
    image.src = objectUrl;
  }
  function clearChatWallpaper() {
    localStorage.removeItem("kb-chat-wallpaper");
    setWallpaper(null);
  }
  async function ask(e: FormEvent) {
    e.preventDefault(); if (!question.trim() || busy) return;
    const q = question.trim(); setQuestion(""); setError(""); setAgentStatus("Checking your knowledge base…"); setBusy(true);
    setMessages(old => [...old, { role: "user", content: q }, { role: "assistant", content: "", sources: [] }]);
    try {
      const res = await fetch(`${API}/api/v1/chat/stream`, { method: "POST", headers: apiHeaders(tenantName, authMode, { "Content-Type": "application/json" }), body: JSON.stringify({ question: q, conversation_id: conversation, answer_style: answerStyle, web_search: webSearchEnabled, location: userLocation }) });
      if (!res.ok || !res.body) throw new Error("Could not connect to the assistant");
      const reader = res.body.getReader(); const decoder = new TextDecoder(); let buffer = ""; let answerText = "";
      while (true) {
        const { value, done } = await reader.read(); if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n"); buffer = frames.pop() || "";
        for (const frame of frames) {
          const ev = frame.match(/^event: (.+)$/m)?.[1]; const raw = frame.match(/^data: (.+)$/m)?.[1]; if (!raw) continue;
          const payload = JSON.parse(raw);
          if (ev === "meta") {
            const nextSources = (payload.sources || []) as Source[];
            const pendingEmail = nextSources.find(source => source.pending_email)?.pending_email;
            const emailSent = nextSources.some(source => source.email_sent);
            const sentDraftIds = new Set(nextSources.filter(source => source.email_sent && source.draft_id).map(source => source.draft_id));
            setConversation(payload.conversation_id);
            setMessages(old => old.map((m, i) => {
              const confirmed = m.pendingEmail && sentDraftIds.has(m.pendingEmail.draft_id);
              return { ...m, ...(confirmed ? { pendingEmail: undefined, emailSent: true } : {}), ...(i === old.length - 1 ? { sources: nextSources, pendingEmail, emailSent } : {}) };
            }));
          }
          if (ev === "status") setAgentStatus(payload.text || "Working…");
          if (ev === "token") { answerText += payload.text || ""; setMessages(old => old.map((m, i) => i === old.length - 1 ? { ...m, content: m.content + payload.text } : m)); }
        }
      }
      if (voiceReplies && answerText.trim()) speakAnswer(answerText);
      await loadConversations();
    } catch (e) { setError(e instanceof Error ? e.message : "Something went wrong"); setMessages(old => old.map((m, i) => i === old.length - 1 ? { ...m, content: "The request could not be completed. Check that the API is running." } : m)); }
    finally { setBusy(false); setAgentStatus(""); }
  }
  function toggleDictation() {
    if (dictating) {
      speechRecognition.current?.stop();
      return;
    }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setError("Voice dictation isn’t supported by this browser. Try Chrome or Edge.");
      return;
    }
    setError("");
    const recognition = new Recognition();
    recognition.lang = navigator.language || "en-US";
    recognition.continuous = true;
    recognition.interimResults = false;
    recognition.onresult = event => {
      const phrase = Array.from(event.results).slice(event.resultIndex).filter(result => result.isFinal).map(result => result[0].transcript.trim()).filter(Boolean).join(" ");
      if (phrase) setQuestion(current => `${current}${current && !/\s$/.test(current) ? " " : ""}${phrase}`);
    };
    recognition.onerror = event => {
      setDictating(false);
      if (event.error === "not-allowed" || event.error === "service-not-allowed") setError("Microphone access was blocked. Allow microphone access in your browser and try again.");
      else if (event.error !== "aborted") setError("Voice dictation stopped. Please try again.");
    };
    recognition.onend = () => setDictating(false);
    speechRecognition.current = recognition;
    try {
      recognition.start();
      setDictating(true);
    } catch {
      setDictating(false);
      setError("Could not start voice dictation. Please try again.");
    }
  }
  function speakAnswer(text: string) {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = navigator.language || "en-US";
    utterance.onstart = () => setSpeechPlaying(true);
    utterance.onend = () => setSpeechPlaying(false);
    utterance.onerror = () => setSpeechPlaying(false);
    window.speechSynthesis.speak(utterance);
  }
  function setVoiceReplyMode(enabled: boolean) {
    if (enabled && !("speechSynthesis" in window)) {
      setError("Spoken replies aren’t supported by this browser.");
      return;
    }
    setVoiceReplies(enabled);
    if (!enabled) {
      window.speechSynthesis?.cancel();
      setSpeechPlaying(false);
    }
  }
  function stopSpeaking() {
    window.speechSynthesis?.cancel();
    setSpeechPlaying(false);
  }
  function toggleLocation() {
    if (userLocation) { setUserLocation(null); return; }
    if (!navigator.geolocation) { setError("Location access isn’t available in this browser."); return; }
    setLocationBusy(true);
    setError("");
    navigator.geolocation.getCurrentPosition(
      position => {
        setUserLocation({ latitude: position.coords.latitude, longitude: position.coords.longitude });
        setLocationBusy(false);
      },
      error => {
        setLocationBusy(false);
        setError(error.code === error.PERMISSION_DENIED ? "Location permission was denied. Allow it in your browser settings, then try again." : "Could not get your location. Check device location settings and try again.");
      },
      { enableHighAccuracy: false, timeout: 12000, maximumAge: 60000 },
    );
  }
  async function remove(id: string) { await fetch(`${API}/api/v1/documents/${id}`, { method: "DELETE", headers: apiHeaders(tenantName, authMode) }); await loadDocs(); }
  async function openConversation(id: string) {
    if (busy) return;
    setError("");
    try {
      const res = await fetch(`${API}/api/v1/conversations/${id}`, { headers: apiHeaders(tenantName, authMode) });
      if (!res.ok) throw new Error("Could not load this conversation");
      const data = await res.json();
      setConversation(data.conversation.id);
      setMessages(data.messages.map((item: { role: "user" | "assistant"; content: string; sources: string | Source[] }) => {
        const sources = typeof item.sources === "string" ? JSON.parse(item.sources || "[]") as Source[] : item.sources;
        return {
          role: item.role,
          content: item.content,
          sources,
          pendingEmail: sources.find(source => source.pending_email)?.pending_email,
          emailSent: sources.some(source => source.email_sent),
        };
      }));
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load this conversation"); }
  }
  async function deleteConversation(id: string) {
    const res = await fetch(`${API}/api/v1/conversations/${id}`, { method: "DELETE", headers: apiHeaders(tenantName, authMode) });
    if (!res.ok) { setError("Could not delete this conversation"); return; }
    if (conversation === id) freshChat();
    await loadConversations();
  }
  async function clearConversationHistory() {
    if (busy || conversations.length === 0) return;
    if (!window.confirm(`Delete all ${conversations.length} conversations and their messages? This can’t be undone.`)) return;
    const res = await fetch(`${API}/api/v1/conversations`, { method: "DELETE", headers: apiHeaders(tenantName, authMode) });
    if (!res.ok) { setError("Could not clear chat history"); return; }
    setConversation(null);
    setMessages([]);
    setError("");
    await loadConversations();
  }
  async function connectGmail() {
    setGmailBusy(true); setError("");
    try {
      const res = await fetch(`${API}/api/v1/connectors/gmail/connect`, { method: "POST", headers: apiHeaders(tenantName, authMode) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not start Gmail connection");
      window.location.assign(data.authorization_url);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not connect Gmail"); setGmailBusy(false); }
  }
  async function disconnectGmail() {
    setGmailBusy(true);
    try {
      const res = await fetch(`${API}/api/v1/connectors/gmail`, { method: "DELETE", headers: apiHeaders(tenantName, authMode) });
      if (!res.ok) throw new Error("Could not disconnect Gmail");
      await loadGmailStatus();
    } catch (e) { setError(e instanceof Error ? e.message : "Could not disconnect Gmail"); }
    finally { setGmailBusy(false); }
  }
  async function connectLinkedin() {
    setLinkedinBusy(true); setError("");
    try {
      const res = await fetch(`${API}/api/v1/connectors/linkedin/connect`, { method: "POST", headers: apiHeaders(tenantName, authMode) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not start LinkedIn connection");
      window.location.assign(data.authorization_url);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not connect LinkedIn"); setLinkedinBusy(false); }
  }
  async function disconnectLinkedin() {
    setLinkedinBusy(true);
    try {
      const res = await fetch(`${API}/api/v1/connectors/linkedin`, { method: "DELETE", headers: apiHeaders(tenantName, authMode) });
      if (!res.ok) throw new Error("Could not disconnect LinkedIn");
      await loadLinkedinStatus();
    } catch (e) { setError(e instanceof Error ? e.message : "Could not disconnect LinkedIn"); }
    finally { setLinkedinBusy(false); }
  }
  async function confirmEmailSend(messageIndex: number, email: PendingEmail) {
    if (!conversation || sendingDraftId) return;
    setSendingDraftId(email.draft_id);
    setError("");
    try {
      const res = await fetch(`${API}/api/v1/connectors/gmail/drafts/${encodeURIComponent(email.draft_id)}/send`, {
        method: "POST",
        headers: apiHeaders(tenantName, authMode, { "Content-Type": "application/json" }),
        body: JSON.stringify({ conversation_id: conversation }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Gmail could not send this email");
      setMessages(old => old.map((message, index) => index !== messageIndex ? message : {
        ...message,
        pendingEmail: undefined,
        emailSent: true,
        sources: (message.sources || []).map(source => source.pending_email?.draft_id === email.draft_id
          ? { ...source, pending_email: undefined, email_sent: true, text: `Email sent to ${email.to} with subject “${email.subject}”.` }
          : source),
      }));
      await loadConversations();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Gmail could not send this email");
    } finally {
      setSendingDraftId("");
    }
  }
  function freshChat() { setConversation(null); setMessages([]); setError(""); }
  if (!authReady) return <main className="auth-shell"><div className="auth-card"><div className="brand-icon">K</div><h1>KnowledgeBase</h1><p>Loading secure sign-in…</p></div></main>;
  if (authMode === "oidc" && !authenticated) return <main className="auth-shell"><div className="auth-card"><div className="brand-icon">K</div><div className="eyebrow">KNOWLEDGEBASE AI WORKSPACE</div><h1>Sign in to continue</h1><p>Use your Google account to securely access your organization’s knowledge base.</p>{error && <div className="error">{error}</div>}{authClientId ? <div id="google-signin-button" className="google-signin-button" /> : <div className="auth-setup"><b>Google sign-in needs setup</b><p>Set <code>OIDC_CLIENT_ID</code> and the OIDC validation settings in the backend environment, then restart the API.</p></div>}<small className="auth-note">Your Google sign-in is separate from connecting Gmail for mailbox search.</small></div></main>;
  return <main className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-icon">K</div><div><b>KnowledgeBase</b><small>AI WORKSPACE</small></div></div>
      <button className="new-chat" onClick={freshChat}><span>＋</span> New conversation</button>
      <div className="history-section">
        <div className="side-label history-heading"><span className="history-heading-label">RECENT CONVERSATIONS <b>{conversations.length}</b></span>{conversations.length > 0 && <button className="clear-history" type="button" onClick={() => void clearConversationHistory()} disabled={busy} title="Delete all chat history">Clear all</button>}</div>
        <div className="history-list">{conversations.map(item => <div key={item.id} className={`history-item ${conversation === item.id ? "active" : ""}`}><button className="history-open" onClick={() => void openConversation(item.id)} title={item.title}><span className="history-icon">◷</span><span className="history-title">{item.title || "New conversation"}</span></button><button className="history-delete" onClick={() => void deleteConversation(item.id)} title="Delete conversation" aria-label={`Delete conversation: ${item.title}`}>×</button></div>)}{conversations.length === 0 && <p className="history-empty">Your conversations will appear here.</p>}</div>
      </div>
      <div className="gmail-integration">
        <div className="side-label integration-heading">INTEGRATIONS</div>
        <div className="gmail-card"><div className="gmail-logo">G</div><div className="gmail-info"><b>Gmail</b><small>{gmailStatus.connected ? gmailStatus.email : gmailStatus.configured ? "Not connected" : "OAuth setup required"}</small></div><button disabled={gmailBusy} onClick={() => { if (gmailStatus.connected) void disconnectGmail(); else if (gmailStatus.configured) void connectGmail(); else setGmailSetupOpen(open => !open); }}>{gmailBusy ? "…" : gmailStatus.connected ? "Disconnect" : gmailStatus.configured ? "Connect" : "Setup"}</button></div>
        {gmailSetupOpen && !gmailStatus.configured && <div className="gmail-setup"><b>Finish Google OAuth setup</b><p>Add <code>GMAIL_CLIENT_ID</code> and <code>GMAIL_CLIENT_SECRET</code> to the backend <code>.env</code>, then restart the backend.</p><p>In Google Cloud, create an OAuth Web application and add this redirect URI:</p><code className="gmail-redirect">http://localhost:8000/api/v1/connectors/gmail/callback</code><a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noreferrer">Open Google Cloud credentials ↗</a><small>Your Gmail password is entered on Google’s sign-in page after setup.</small></div>}
        <div className="gmail-capabilities">{gmailStatus.configured ? "Search email · review and send messages" : "Add Google OAuth credentials to .env"}</div>
        <div className="gmail-card linkedin-card"><div className="gmail-logo linkedin-logo">in</div><div className="gmail-info"><b>LinkedIn</b><small>{linkedinStatus.connected ? linkedinStatus.name || linkedinStatus.email || "Connected" : linkedinStatus.configured ? "Not connected" : "OAuth setup required"}</small></div><button disabled={linkedinBusy} onClick={() => { if (linkedinStatus.connected) void disconnectLinkedin(); else if (linkedinStatus.configured) void connectLinkedin(); else setLinkedinSetupOpen(open => !open); }}>{linkedinBusy ? "…" : linkedinStatus.connected ? "Disconnect" : linkedinStatus.configured ? "Connect" : "Setup"}</button></div>
        {linkedinSetupOpen && !linkedinStatus.configured && <div className="gmail-setup"><b>Finish LinkedIn OAuth setup</b><p>Create a LinkedIn app, enable <code>Sign In with LinkedIn using OpenID Connect</code>, then add <code>LINKEDIN_CLIENT_ID</code> and <code>LINKEDIN_CLIENT_SECRET</code> to the backend <code>.env</code>.</p><p>Register this authorized redirect URL:</p><code className="gmail-redirect">http://localhost:8000/api/v1/connectors/linkedin/callback</code><a href="https://www.linkedin.com/developers/apps" target="_blank" rel="noreferrer">Open LinkedIn Developer Portal ↗</a><small>Profile and email access use LinkedIn’s OpenID Connect permissions. Other LinkedIn API products need separate approval.</small></div>}
        <div className="gmail-capabilities">{linkedinStatus.configured ? "LinkedIn profile · OpenID Connect" : "Add LinkedIn OAuth credentials to .env"}</div>
        <div className="gmail-card browser-card"><div className="gmail-logo browser-logo">◎</div><div className="gmail-info"><b>Browser</b><small>{webSearchAvailable ? webSearchEnabled ? "Web browsing is on" : "Ready to browse" : "API key setup required"}</small></div><button onClick={() => { if (webSearchAvailable) setWebSearchEnabled(enabled => !enabled); else setWebSetupOpen(open => !open); }}>{webSearchAvailable ? webSearchEnabled ? "Turn off" : "Turn on" : "Setup"}</button></div>
        {webSetupOpen && !webSearchAvailable && <div className="gmail-setup"><b>Set up web browsing</b><p>Add <code>TAVILY_API_KEY</code> to the backend <code>.env</code>, then restart the API.</p><a href="https://app.tavily.com/home" target="_blank" rel="noreferrer">Open Tavily dashboard ↗</a><small>After setup, use Browse web in the chat composer to include public web results and source links.</small></div>}
        <div className="gmail-capabilities">{webSearchAvailable ? "Search the public web · cite sources" : "Add TAVILY_API_KEY to .env"}</div>
      </div>
      {authMode === "demo" && <><div className="side-label">WORKSPACE</div><label className="tenant-label">Organization<input value={tenantName} onChange={e => setTenantName(e.target.value || "demo")} onBlur={() => localStorage.setItem("kb-tenant", tenantName)} /></label></>}
      <div className="side-label docs-heading">KNOWLEDGE BASE <span>{docs.length}</span></div>
      <div className="doc-list">{docs.map(d => <div className="doc-row" key={d.id}><div className="file-icon">▤</div><div className="doc-info"><span title={d.name}>{d.name}</span><small>{d.status} · {d.chunks} chunks</small></div><button title="Delete document" className="delete" onClick={() => void remove(d.id)}>×</button></div>)}{!docs.length && <p className="empty-docs">No documents yet. Add a file to get started.</p>}</div>
      <label className={`upload ${uploading ? "disabled" : ""}`}><span>{uploading ? "Indexing…" : "+ Add documents"}</span><small>PDF, DOCX, CSV, TXT, MD</small><input type="file" accept=".pdf,.docx,.csv,.txt,.md" disabled={uploading} onChange={e => void upload(e.target.files?.[0])} /></label>
      <div className="sidebar-footer"><div className="avatar">{authMode === "oidc" ? "G" : "A"}</div><div><b>{authMode === "oidc" ? "Google account" : "Admin"}</b><small>{authMode === "oidc" ? "Signed in" : "Workspace member"}</small></div>{authMode === "oidc" ? <button className="sign-out" onClick={signOut}>Sign out</button> : <span className="online-dot" />}</div>
    </aside>
    <section className={`main ${wallpaper ? "has-wallpaper" : ""}`} style={wallpaper ? { backgroundImage: `linear-gradient(135deg, rgba(248,251,247,.86), rgba(246,250,245,.90)), url("${wallpaper}")` } : undefined}><header className="topbar"><div><span className="crumb">Workspace</span><span className="slash">/</span><b>Knowledge assistant</b></div><div className="topbar-actions"><label className="wallpaper-button" title="Choose a wallpaper for this browser"><span aria-hidden="true">▧</span><span>Wallpaper</span><input type="file" accept="image/*" onChange={e => { setChatWallpaper(e.target.files?.[0]); e.currentTarget.value = ""; }} /></label>{wallpaper && <button className="wallpaper-reset" onClick={clearChatWallpaper}>Reset</button>}<div className="online"><i /> All systems operational</div></div></header>
      <div className="chat-wrap"><div className="chat-content">
        {messages.length === 0 ? <div className="welcome"><div className="spark">✳</div><div className="eyebrow">YOUR COMPANY KNOWLEDGE, CONNECTED</div><h1 aria-label={welcomeHeadline}><span>{typedHeadline.slice(0, 19)}{typedHeadline.length <= 19 && <i className="headline-caret" aria-hidden="true" />}</span><br /><span>{typedHeadline.length > 19 ? typedHeadline.slice(20, 23) : ""}{typedHeadline.length > 23 && <em>{typedHeadline.slice(23)}</em>}{typedHeadline.length > 19 && <i className="headline-caret" aria-hidden="true" />}</span></h1><p>Ask your documents, connected Gmail, or LinkedIn profile.<br />Turn on Browse web for current public information.</p><div className="suggestions"><button onClick={() => setQuestion("Summarize the key policies in our documents")}>✧ <span>Summarize our key policies</span><b>↗</b></button><button onClick={() => setQuestion("What are the important dates and deadlines?")}>◷ <span>Find dates and deadlines</span><b>↗</b></button><button onClick={() => setQuestion("What do the documents say about employee benefits?")}>⌕ <span>Explore a specific topic</span><b>↗</b></button></div></div> : <div className="messages">{messages.map((m, i) => <div className={`message ${m.role}`} key={i}><div className="message-avatar">{m.role === "user" ? "A" : "✳"}</div><div className="message-body"><div className="message-name">{m.role === "user" ? "You" : "KnowledgeBase AI"}</div><div className={`message-text ${m.role === "assistant" ? "markdown-body" : ""}`}>{m.role === "assistant" && m.content ? <ReactMarkdown remarkPlugins={[remarkGfm]}>{cleanMarkdown(m.content)}</ReactMarkdown> : m.content || (busy ? <span className="agent-progress"><span className="typing"><i /><i /><i /></span>{agentStatus || "Working…"}</span> : "")}</div>{m.pendingEmail && <section className="email-confirmation"><div className="email-review-heading"><b>Review email before sending</b><span>Not sent yet</span></div><div className="email-review-fields"><div><small>TO</small><b>{m.pendingEmail.to}</b></div><div><small>SUBJECT</small><b>{m.pendingEmail.subject}</b></div></div><div className="email-review-body">{m.pendingEmail.body}</div><div className="email-approval-hint">Or reply <b>“send it”</b> in chat to confirm.</div><button className="email-send-button" disabled={sendingDraftId === m.pendingEmail.draft_id} onClick={() => void confirmEmailSend(i, m.pendingEmail!)}>{sendingDraftId === m.pendingEmail.draft_id ? "Sending…" : "Send email"}</button></section>}{m.emailSent && <div className="email-sent-status">✓ Email sent from Gmail</div>}{m.role === "assistant" && m.sources && m.sources.length > 0 && <div className="sources"><div className="source-title">SOURCES <span>{m.sources.length}</span></div>{m.sources.map((s, j) => <details key={j} className="source"><summary><span className="source-number">{j + 1}</span><span>{s.document}</span><small>{s.page ? `Page ${s.page}` : s.url ? "Web" : "Document"}</small></summary><p>{s.text}</p>{s.url && <a className="source-link" href={s.url} target="_blank" rel="noreferrer">Open source ↗</a>}</details>)}</div>}</div></div>)}<div ref={bottom} /></div>}
      </div><div className="composer-area">{error && <div className="error">{error}</div>}{userLocation && <div className="location-note">Using your approximate location for location-aware answers. <button type="button" onClick={() => setUserLocation(null)}>Remove</button></div>}<form className="composer" onSubmit={ask}><textarea value={question} onChange={e => setQuestion(e.target.value)} placeholder={dictating ? "Listening… speak your question" : webSearchEnabled ? "Ask about your documents and browse the public web…" : "Ask anything about your knowledge base…"} rows={1} onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} /><button type="button" className={`dictation-button ${dictating ? "listening" : ""}`} onClick={toggleDictation} disabled={busy} aria-label={dictating ? "Stop voice dictation" : "Start voice dictation"} aria-pressed={dictating} title={dictating ? "Stop dictation" : "Voice dictation"}><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3m-4 0h8"/></svg></button><button type="submit" disabled={busy || !question.trim()} aria-label="Send question">↑</button></form><div className="composer-hint"><span>AI responses can make mistakes. Verify with the cited sources.</span><span className="composer-options"><button type="button" className={`location-toggle ${userLocation ? "active" : ""}`} onClick={toggleLocation} disabled={locationBusy || busy} aria-pressed={Boolean(userLocation)} title={userLocation ? "Stop sharing location" : "Share your location for location-aware answers"}>{locationBusy ? "Getting location…" : userLocation ? "⌖ Location on" : "⌖ Use location"}</button><label className={`web-search-toggle ${voiceReplies ? "active" : ""}`} title="Read new assistant answers aloud"><input type="checkbox" checked={voiceReplies} onChange={e => setVoiceReplyMode(e.target.checked)} /><span>◖ Voice replies</span></label>{speechPlaying && <button className="stop-speaking" type="button" onClick={stopSpeaking}>Stop audio</button>}<label className={`web-search-toggle ${webSearchEnabled ? "active" : ""}`} title={webSearchAvailable ? "Search the web and read relevant page content" : "Add TAVILY_API_KEY to the backend .env to enable web browsing"}><input type="checkbox" checked={webSearchEnabled} disabled={!webSearchAvailable || busy} onChange={e => setWebSearchEnabled(e.target.checked)} /><span>⌕ {webSearchAvailable ? "Browse web" : "Browse web setup"}</span></label><label htmlFor="answer-style">Answer</label><select id="answer-style" value={answerStyle} onChange={e => setAnswerStyle(e.target.value as "concise" | "balanced" | "detailed")}><option value="concise">Concise</option><option value="balanced">Balanced</option><option value="detailed">Detailed</option></select><span>↵ Send&nbsp;&nbsp; ⇧↵ New line</span></span></div></div></div>
    </section>
  </main>;
}
