import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Inbox } from "./api";
import { Button, Card, Problem } from "./ui";
import { time } from "./words";

/** Messages about this person's trips or patients. They arrive a moment after each change. */
export function Updates() {
  const queryClient = useQueryClient();
  const inbox = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api.get<Inbox>("/notifications"),
    refetchInterval: 5000,
  });
  const read = useMutation({
    mutationFn: (id: number) => api.post("/notifications/read", { id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const items = inbox.data?.items ?? [];
  const newest = items[0];
  if (!inbox.data || !newest) return null;
  return (
    <Card title={inbox.data.unread > 0 ? `Updates (${inbox.data.unread} new)` : "Updates"}>
      <ul>
        {items.slice(0, 8).map((item) => (
          <li key={item.id} className="border-t border-line py-2">
            <p className={item.read_at ? "" : "font-semibold"}>
              {item.message}
              {!item.read_at && <span className="sr-only"> (new)</span>}
            </p>
            <p className="text-sm text-quiet">
              Case #{item.incident_id}, {time(item.created_at)}
            </p>
          </li>
        ))}
      </ul>
      <Problem error={read.error} />
      {inbox.data.unread > 0 && (
        <Button disabled={read.isPending} onClick={() => read.mutate(newest.id)}>
          Mark all as read
        </Button>
      )}
    </Card>
  );
}
