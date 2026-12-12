-- The vector extension is provisioned by the database operator. This
-- migration will not install or upgrade an extension implicitly.
DO $preflight$
BEGIN
    IF to_regtype('public.vector') IS NULL THEN
        RAISE EXCEPTION 'pgvector public.vector type is required; install it through the approved database process first';
    END IF;
    IF to_regclass('public.medical_knowledge_chunks') IS NULL THEN
        RAISE EXCEPTION 'medical_knowledge_chunks must exist before embeddings';
    END IF;
END
$preflight$;

CREATE TABLE public.medical_knowledge_embeddings (
    chunk_uid text PRIMARY KEY REFERENCES public.medical_knowledge_chunks(chunk_uid) ON DELETE CASCADE,
    embedding_model text NOT NULL,
    dimensions bigint NOT NULL,
    embedding public.vector NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL
);
CREATE INDEX idx_medical_embeddings_model
    ON public.medical_knowledge_embeddings(embedding_model,dimensions);

-- This schema alone does not install a vector-distance index; the current
-- application declares only the model/dimension lookup index above.
