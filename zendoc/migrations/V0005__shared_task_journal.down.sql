DO $rollback$
BEGIN
    IF EXISTS (SELECT 1 FROM public.agent_task_events)
       OR EXISTS (SELECT 1 FROM public.agent_task_evidence)
       OR EXISTS (SELECT 1 FROM public.agent_task_dependencies) THEN
        RAISE EXCEPTION 'refusing rollback: shared task journal rows exist';
    END IF;
END
$rollback$;
DROP TABLE public.agent_task_events RESTRICT;
DROP TABLE public.agent_task_evidence RESTRICT;
DROP TABLE public.agent_task_dependencies RESTRICT;
