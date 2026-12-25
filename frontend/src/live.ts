import { useCallback, useEffect, useRef, useState } from "react";
import { type LivePicture, tokenForSocket } from "./api";

const SIGN_IN_AGAIN = 4401;
const FIRST_WAIT = 500;
const LONGEST_WAIT = 5000;

/**
 * A connection that repairs itself. `connected` means messages are really arriving: an open
 * connection that has gone quiet counts as lost, because a phone in a tunnel looks the same.
 */
export function useSocket(
  path: string | null,
  quietAfter: number,
  onMessage: (message: unknown) => void,
  onOpen?: () => void,
) {
  const [connected, setConnected] = useState(false);
  const socket = useRef<WebSocket | null>(null);
  const handlers = useRef({ onMessage, onOpen });
  useEffect(() => {
    handlers.current = { onMessage, onOpen };
  });

  useEffect(() => {
    if (path === null) return;
    let stopped = false;
    let tries = 0;
    let renewToken = false;
    let retry: ReturnType<typeof setTimeout>;
    let quiet: ReturnType<typeof setTimeout>;

    function again() {
      if (stopped) return;
      setConnected(false);
      // Spread out, so a thousand screens do not all return in the same instant.
      const wait = Math.min(FIRST_WAIT * 2 ** tries, LONGEST_WAIT) * (0.5 + Math.random() / 2);
      tries += 1;
      retry = setTimeout(open, wait);
    }

    async function open() {
      let token: string | null;
      try {
        token = await tokenForSocket(renewToken);
      } catch {
        again(); // no network yet
        return;
      }
      if (stopped || token === null) return;
      renewToken = false;
      const current = new WebSocket(window.location.origin.replace(/^http/, "ws") + path);
      socket.current = current;
      const listen = () => {
        clearTimeout(quiet);
        quiet = setTimeout(() => current.close(), quietAfter);
      };
      listen();
      current.onopen = () => {
        current.send(JSON.stringify({ token }));
        handlers.current.onOpen?.();
      };
      current.onmessage = (event) => {
        tries = 0;
        listen();
        setConnected(true);
        handlers.current.onMessage(JSON.parse(event.data));
      };
      current.onclose = (event) => {
        clearTimeout(quiet);
        renewToken = event.code === SIGN_IN_AGAIN;
        if (socket.current === current) {
          socket.current = null;
          again();
        }
      };
    }

    open();
    return () => {
      stopped = true;
      clearTimeout(retry);
      clearTimeout(quiet);
      const current = socket.current;
      socket.current = null;
      current?.close();
      setConnected(false);
    };
  }, [path, quietAfter]);

  const send = useCallback((message: unknown) => {
    if (socket.current?.readyState !== WebSocket.OPEN) return false;
    socket.current.send(JSON.stringify(message));
    return true;
  }, []);
  return { connected, send };
}

/** The city, once a second. The last picture stays while the connection is being repaired. */
export function useLivePicture() {
  const [picture, setPicture] = useState<LivePicture | null>(null);
  const { connected } = useSocket("/ws/live", 5000, (message) =>
    setPicture(message as LivePicture),
  );
  return { picture, connected };
}

export function useNow(every: number) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), every);
    return () => clearInterval(timer);
  }, [every]);
  return now;
}
