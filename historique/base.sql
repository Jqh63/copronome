-- Historique posé par la base : l'état d'avant et d'après de chaque ligne,
-- quel que soit le chemin d'écriture (page, commande, SQL brut, écriture en masse).
--
-- Rejoué par le rôle propriétaire après chaque `migrate` (historique.apps) :
-- modifier ce fichier suffit, sans migration. Le rôle de l'app n'a que la
-- lecture de historique_ligne (appliquer_droits_base) ; il n'y agit que par les
-- fonctions ci-dessous, qui tournent sous le propriétaire (SECURITY DEFINER).
-- pg_temp en dernier : une table temporaire ne masque jamais une vraie table.
--
-- Limite : l'auteur et le numéro de geste sont déclarés par l'app. Les états,
-- la date et l'opération viennent de la base.

-- Colonnes et types d'une table : un état noté sous une autre forme ne se remet pas.
CREATE OR REPLACE FUNCTION historique_forme(p_table regclass) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT md5(string_agg(attname || ' ' || format_type(atttypid, NULL), ',' ORDER BY attname))
    FROM pg_attribute WHERE attrelid = p_table AND attnum > 0 AND NOT attisdropped
$$;

-- Arguments du trigger : colonnes jamais notées (secrets), et si un geste s'annule.
CREATE OR REPLACE FUNCTION historique_noter() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp SET timezone = 'UTC' AS $$
DECLARE
    v_exclues text[] := TG_ARGV[0]::text[];
    v_avant jsonb;
    v_apres jsonb;
BEGIN
    IF TG_OP <> 'INSERT' THEN v_avant := to_jsonb(OLD) - v_exclues; END IF;
    IF TG_OP <> 'DELETE' THEN v_apres := to_jsonb(NEW) - v_exclues; END IF;
    IF v_avant = v_apres THEN RETURN NULL; END IF;  -- rien de noté n'a changé
    INSERT INTO historique_ligne
        (cree_le, geste, acteur_id, origine, annule, table_nom, objet_id, avant, apres, forme, annulable, effacee)
    VALUES (
        clock_timestamp(),
        -- Hors d'un geste déclaré : une transaction = un geste. L'heure distingue
        -- deux transactions de même numéro, avant et après une restauration.
        COALESCE(
            NULLIF(current_setting('copronome.geste', true), ''),
            'tx-' || pg_current_xact_id() || '-' || extract(epoch FROM now())::bigint
        ),
        NULLIF(current_setting('copronome.acteur', true), '')::bigint,
        COALESCE(current_setting('copronome.origine', true), ''),
        COALESCE(current_setting('copronome.annule', true), ''),
        TG_TABLE_NAME,
        (COALESCE(v_apres, v_avant) ->> 'id')::bigint,
        v_avant, v_apres, historique_forme(TG_RELID), TG_ARGV[1]::boolean, false
    );
    RETURN NULL;
END
$$;

-- Poser un trigger demande EXECUTE : sans ce retrait, l'app le poserait sur une
-- table à elle et ferait noter des états inventés. Les triggers posés tournent toujours.
REVOKE EXECUTE ON FUNCTION historique_noter() FROM PUBLIC;

-- L'historique ne se réécrit pas, même par erreur du propriétaire.
CREATE OR REPLACE FUNCTION historique_proteger() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP <> 'TRUNCATE' AND current_setting('copronome.entretien', true) = 'oui' THEN
        RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    RAISE EXCEPTION 'historique : % refusé', TG_OP USING ERRCODE = 'insufficient_privilege';
END
$$;

-- Remplace la fonction de audit/0002 : l'annulation d'un geste retire la ligne
-- qu'il avait écrite dans un journal en ajout seul (elle reste dans
-- l'historique). Jamais dans le journal d'audit.
CREATE OR REPLACE FUNCTION copronome_ajout_seul() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND TG_TABLE_NAME <> 'audit_journalaudit'
        AND current_setting('copronome.annulation', true) = 'oui' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'journal en ajout seul : % refusé sur %', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END
$$;

-- Remet chaque ligne d'un geste dans son état d'avant, de la dernière à la
-- première. Tout ou rien : refusé dès qu'une ligne n'est plus dans l'état que
-- le geste a laissé. L'annulation est notée comme un geste, donc s'annule aussi.
CREATE OR REPLACE FUNCTION historique_annuler(p_geste text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp SET timezone = 'UTC' AS $$
DECLARE
    l historique_ligne%ROWTYPE;
    v_actuel jsonb;
    v_colonnes text;
    v_nombre integer := 0;
BEGIN
    PERFORM set_config('copronome.annule', p_geste, true), set_config('copronome.annulation', 'oui', true);
    FOR l IN SELECT * FROM historique_ligne WHERE geste = p_geste ORDER BY id DESC LOOP
        IF l.effacee THEN
            RAISE EXCEPTION 'des données de ce geste ont été effacées';
        ELSIF NOT l.annulable THEN
            RAISE EXCEPTION 'ce geste touche un compte ou un accès, qui se gère depuis « Membres »';
        ELSIF to_regclass(format('public.%I', l.table_nom)) IS NULL
            OR l.forme <> historique_forme(to_regclass(format('public.%I', l.table_nom))) THEN
            RAISE EXCEPTION 'l''application a changé de version depuis (table %)', l.table_nom;
        END IF;
        EXECUTE format('SELECT to_jsonb(t) FROM public.%I t WHERE id = $1 FOR UPDATE', l.table_nom)
            INTO v_actuel USING l.objet_id;
        IF v_actuel IS DISTINCT FROM l.apres THEN
            RAISE EXCEPTION 'la ligne % n° % a changé depuis', l.table_nom, l.objet_id;
        END IF;
        IF l.avant IS NULL THEN
            EXECUTE format('DELETE FROM public.%I WHERE id = $1', l.table_nom) USING l.objet_id;
        ELSIF l.apres IS NULL THEN
            EXECUTE format('INSERT INTO public.%1$I SELECT * FROM jsonb_populate_record(NULL::public.%1$I, $1)',
                l.table_nom) USING l.avant;
        ELSE
            SELECT string_agg(quote_ident(c), ', ') INTO v_colonnes FROM jsonb_object_keys(l.avant) c;
            EXECUTE format('UPDATE public.%1$I SET (%2$s) ='
                ' (SELECT %2$s FROM jsonb_populate_record(NULL::public.%1$I, $1)) WHERE id = $2',
                l.table_nom, v_colonnes) USING l.avant, l.objet_id;
        END IF;
        v_nombre := v_nombre + 1;
    END LOOP;
    -- Clés étrangères vérifiées ici, pas au COMMIT : le contrôle à blanc les voit.
    SET CONSTRAINTS ALL IMMEDIATE;
    SET CONSTRAINTS ALL DEFERRED;
    PERFORM set_config('copronome.annule', '', true), set_config('copronome.annulation', '', true);
    RETURN v_nombre;
END
$$;

-- L'effacement d'une personne vaut aussi pour son historique. La fonction ne sert
-- qu'après l'effacement de la fiche ou du compte (copro.purge) : elle ne permet
-- pas de vider le passé d'une fiche encore remplie. Les lignes restent, datées et
-- marquées « effacee » : l'effacement se voit.
CREATE OR REPLACE FUNCTION historique_effacer(p_table text, p_id bigint) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_nombre integer;
BEGIN
    IF NOT (
        p_table = 'copro_personne'
            AND EXISTS (SELECT FROM copro_personne WHERE id = p_id AND efface_le IS NOT NULL
                AND nom = 'Personne effacée'
                AND prenom || email || telephone || adresse_postale || notes = '')
        OR p_table = 'auth_user'
            AND EXISTS (SELECT FROM auth_user WHERE id = p_id AND username = 'compte-efface-' || p_id)
    ) THEN
        RAISE EXCEPTION '% n° % n''est pas effacé : son historique reste', p_table, p_id;
    END IF;
    PERFORM set_config('copronome.entretien', 'oui', true);
    UPDATE historique_ligne SET avant = NULL, apres = NULL, effacee = true
    WHERE NOT effacee AND (
        table_nom = p_table AND objet_id = p_id
        OR table_nom = 'acces_invitation' AND p_table = 'copro_personne'
            AND p_id IN ((avant ->> 'personne_id')::bigint, (apres ->> 'personne_id')::bigint)
        OR table_nom = 'account_emailaddress' AND p_table = 'auth_user'
            AND p_id IN ((avant ->> 'user_id')::bigint, (apres ->> 'user_id')::bigint)
    );
    GET DIAGNOSTICS v_nombre = ROW_COUNT;
    PERFORM set_config('copronome.entretien', '', true);
    RETURN v_nombre;
END
$$;

-- Durée fixée ici, sans argument : l'app ne peut pas vider l'historique récent.
CREATE OR REPLACE FUNCTION historique_purger() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_nombre integer;
BEGIN
    PERFORM set_config('copronome.entretien', 'oui', true);
    DELETE FROM historique_ligne WHERE cree_le < now() - interval '12 months';
    GET DIAGNOSTICS v_nombre = ROW_COUNT;
    PERFORM set_config('copronome.entretien', '', true);
    RETURN v_nombre;
END
$$;

CREATE OR REPLACE TRIGGER protege BEFORE UPDATE OR DELETE ON historique_ligne
    FOR EACH ROW EXECUTE FUNCTION historique_proteger();
CREATE OR REPLACE TRIGGER protege_truncate BEFORE TRUNCATE ON historique_ligne
    FOR EACH STATEMENT EXECUTE FUNCTION historique_proteger();
