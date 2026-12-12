DO $rollback$
BEGIN
    IF to_regclass('public.medical_knowledge_embeddings') IS NOT NULL
       AND EXISTS (SELECT 1 FROM public.medical_knowledge_embeddings) THEN
        RAISE EXCEPTION 'refusing rollback: medical embedding rows exist';
    END IF;
END
$rollback$;
DROP TABLE IF EXISTS public.medical_knowledge_embeddings RESTRICT;
