"""Transactional schema changes for indexed queue claims."""

# Install both triggers and backfill in the same transaction. Writers see either
# the original schema or a fully populated priority index.
UPGRADE = (
    "LOCK TABLE public.alpha_bridge_state IN SHARE ROW EXCLUSIVE MODE",
    """ALTER TABLE public.resource_projection_requests
       ADD COLUMN staff_edit boolean NOT NULL DEFAULT false""",
    """CREATE FUNCTION public.geomg_set_request_priority() RETURNS trigger
       LANGUAGE plpgsql AS $$
       BEGIN
         NEW.staff_edit := NOT EXISTS (
           SELECT FROM public.alpha_bridge_state b WHERE b.resource_id = NEW.resource_id
             AND b.resource_version = NEW.resource_version
         );
         RETURN NEW;
       END $$""",
    """CREATE TRIGGER geomg_set_request_priority
       BEFORE INSERT OR UPDATE OF resource_id, resource_version, visible_at
       ON public.resource_projection_requests
       FOR EACH ROW WHEN (NEW.visible_at IS NULL)
       EXECUTE FUNCTION public.geomg_set_request_priority()""",
    """CREATE FUNCTION public.geomg_sync_bridge_priority() RETURNS trigger
       LANGUAGE plpgsql AS $$
       BEGIN
         IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.resource_id <> NEW.resource_id) THEN
           UPDATE public.resource_projection_requests SET staff_edit = true
           WHERE resource_id = OLD.resource_id AND visible_at IS NULL AND NOT staff_edit;
         END IF;
         IF TG_OP <> 'DELETE' THEN
           UPDATE public.resource_projection_requests
           SET staff_edit = (resource_version IS DISTINCT FROM NEW.resource_version)
           WHERE resource_id = NEW.resource_id AND visible_at IS NULL
             AND staff_edit IS DISTINCT FROM
                 (resource_version IS DISTINCT FROM NEW.resource_version);
         END IF;
         RETURN NULL;
       END $$""",
    """CREATE TRIGGER geomg_sync_bridge_priority
       AFTER INSERT OR DELETE OR UPDATE OF resource_id, resource_version
       ON public.alpha_bridge_state
       FOR EACH ROW EXECUTE FUNCTION public.geomg_sync_bridge_priority()""",
    """UPDATE public.resource_projection_requests p SET staff_edit = true
       WHERE p.visible_at IS NULL AND NOT EXISTS (
         SELECT FROM public.alpha_bridge_state b WHERE b.resource_id = p.resource_id
           AND b.resource_version = p.resource_version
       )""",
    """CREATE INDEX geomg_pending_priority_idx ON public.resource_projection_requests
       (staff_edit DESC, next_attempt_at, created_at) WHERE visible_at IS NULL""",
)
