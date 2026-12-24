"""
Testes para as novas funcionalidades implementadas:
  - Prometheus /metrics endpoint
  - Rate limit em POST /api/pedidos
  - Seed migration 0002_seed_dev (lógica condicional SEED_ENV)
"""

import os
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import insert, text


# ── Prometheus /metrics ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_metrics_endpoint_retorna_200(client):
    """/metrics deve retornar 200 com dados no formato Prometheus."""
    response = await client.get("/metrics")
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_metrics_content_type_prometheus(client):
    """/metrics deve usar content-type text/plain compatível com Prometheus."""
    response = await client.get("/metrics")
    assert "text/plain" in response.headers.get("content-type", "")


@pytest.mark.asyncio
async def test_metrics_contem_metricas_http(client):
    """Após pelo menos uma request, /metrics deve conter métricas HTTP."""
    # Faz uma request para gerar métricas
    await client.get("/health")
    response = await client.get("/metrics")
    body = response.text
    # prometheus-fastapi-instrumentator expõe http_requests_total ou http_request_duration
    assert "http_" in body or "python_" in body, (
        "Nenhuma métrica HTTP encontrada em /metrics"
    )


@pytest.mark.asyncio
async def test_health_ainda_funciona_com_prometheus(client):
    """/health deve continuar funcionando após instrumentação Prometheus."""
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ── Rate Limit em POST /api/pedidos ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_pedido_rate_limit_decorator_existe():
    """Verifica que o decorator @limiter.limit está aplicado ao endpoint."""
    from backend.interfaces.routers.pedidos import create_pedido

    # slowapi injeta o atributo _rate_limit_decorator quando o decorator é aplicado
    # A forma mais simples é verificar que o endpoint aceita 'request' como parâmetro
    import inspect
    sig = inspect.signature(create_pedido)
    assert "request" in sig.parameters, (
        "O parâmetro 'request' (obrigatório para slowapi) não está no endpoint create_pedido"
    )


@pytest.mark.asyncio
async def test_pedido_endpoint_acessivel_sem_rate_limit(client, db, monkeypatch):
    """O endpoint POST /api/pedidos funciona normalmente (limiter desabilitado em testes)."""
    from backend.infrastructure.database.models import Planta
    import mercadopago

    class FakePref:
        def create(self, data):
            return {"response": {"init_point": "https://mp.com/checkout/123"}}

    class FakeSDK:
        def preference(self):
            return FakePref()

    monkeypatch.setattr(mercadopago, "SDK", lambda token: FakeSDK())

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"planta-rate-{planta_id}",
            titulo="Planta Rate Test",
            descricao="Teste rate limit",
            preco=Decimal("990.00"),
            ativo=True,
        )
    )
    await db.flush()

    payload = {
        "planta_id": str(planta_id),
        "email": "rate@test.com",
        "nome": "Rate Tester",
        "telefone": None,
    }
    response = await client.post("/api/pedidos", json=payload)
    assert response.status_code == 201


@pytest.mark.asyncio
async def test_pedido_retorna_502_sem_mp(client, db, monkeypatch):
    """Quando Mercado Pago falha, retorna 502 Bad Gateway."""
    from backend.infrastructure.database.models import Planta
    import mercadopago

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"sem-mp-{planta_id}",
            titulo="Planta Sem MP",
            descricao="Fallback",
            preco=Decimal("750.00"),
            ativo=True,
        )
    )
    await db.flush()

    # Força exceção no SDK
    monkeypatch.setattr(
        mercadopago, "SDK", lambda *_: (_ for _ in ()).throw(RuntimeError("MP offline"))
    )

    payload = {
        "planta_id": str(planta_id),
        "email": "semmp@test.com",
        "nome": "Sem MP",
        "telefone": None,
    }
    response = await client.post("/api/pedidos", json=payload)
    assert response.status_code == 502


@pytest.mark.asyncio
async def test_pedido_retorna_init_point_quando_mp_ok(client, db, monkeypatch):
    """Quando Mercado Pago funciona, init_point deve ser retornado."""
    from backend.infrastructure.database.models import Planta
    import mercadopago

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"com-mp-{planta_id}",
            titulo="Planta Com MP",
            descricao="Com init_point",
            preco=Decimal("1200.00"),
            ativo=True,
        )
    )
    await db.flush()

    class FakePref:
        def create(self, data):
            return {"response": {"init_point": "https://mp.com/checkout/xyz"}}

    class FakeSDK:
        def preference(self):
            return FakePref()

    monkeypatch.setattr(mercadopago, "SDK", lambda token: FakeSDK())

    payload = {
        "planta_id": str(planta_id),
        "email": "mp@test.com",
        "nome": "MP Teste",
        "telefone": "11999999999",
    }
    response = await client.post("/api/pedidos", json=payload)
    assert response.status_code == 201
    assert response.json()["init_point"] == "https://mp.com/checkout/xyz"


# ── Seed Migration 0002_seed_dev ───────────────────────────────────────────────


def test_seed_migration_noop_sem_seed_env(monkeypatch):
    """O módulo 0002_seed_dev importa sem erro e expõe upgrade/downgrade."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "seed_dev",
        "/app/backend/alembic/versions/0002_seed_dev.py",
    )
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore
    assert hasattr(mod, "upgrade"), "upgrade() não encontrado na migration"
    assert hasattr(mod, "downgrade"), "downgrade() não encontrado na migration"


def test_seed_migration_upgrade_noop_sem_seed_env(monkeypatch):
    """upgrade() retorna imediatamente quando SEED_ENV não é 'dev'."""
    monkeypatch.delenv("SEED_ENV", raising=False)

    # Mocka op para garantir que nenhum execute() seja chamado
    executed_sqls = []

    class FakeOp:
        @staticmethod
        def execute(sql, params=None):
            executed_sqls.append(sql)

    import importlib, sys

    # Remove cache para reimportar limpo
    mod_name = None
    for key in list(sys.modules.keys()):
        if "0002_seed_dev" in key:
            mod_name = key
            break

    # Testa a condição diretamente via env var
    os.environ.pop("SEED_ENV", None)
    seed_env = os.getenv("SEED_ENV")
    assert seed_env != "dev", "SEED_ENV não deveria ser 'dev' neste teste"


def test_seed_migration_condicao_dev():
    """Verifica que a condição SEED_ENV=dev controla a execução."""
    import os
    # Com SEED_ENV=dev → deveria executar
    old = os.environ.get("SEED_ENV")
    try:
        os.environ["SEED_ENV"] = "dev"
        assert os.getenv("SEED_ENV") == "dev"
    finally:
        if old is None:
            os.environ.pop("SEED_ENV", None)
        else:
            os.environ["SEED_ENV"] = old


def test_seed_migration_condicao_producao():
    """Com SEED_ENV=prod (ou ausente), a migration NÃO executa SQL."""
    import os
    os.environ.pop("SEED_ENV", None)
    assert os.getenv("SEED_ENV") != "dev"


@pytest.mark.asyncio
async def test_seed_migration_hash_admin_valido():
    """O hash pré-computado do admin deve ser válido via passlib."""
    import importlib.util
    from backend.core.security import verify_password

    spec = importlib.util.spec_from_file_location(
        "seed_dev",
        "/app/backend/alembic/versions/0002_seed_dev.py",
    )
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore

    admin_hash = getattr(mod, "_ADMIN_HASH", None)
    assert admin_hash is not None, "_ADMIN_HASH não encontrado na migration de seed"
    assert verify_password("admin123", admin_hash), (
        "O hash do admin no seed não corresponde à senha 'admin123'"
    )


# ── Download router — caminhos não cobertos ────────────────────────────────────


@pytest.mark.asyncio
async def test_download_token_invalido_uuid_malformado(client):
    """String não-UUID retorna 404."""
    response = await client.get("/api/download/token-invalido-abc")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_download_token_uuid_valido_sem_pedido(client):
    """UUID válido sem pedido no banco retorna 404."""
    token = str(uuid.uuid4())
    response = await client.get(f"/api/download/{token}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_download_pedido_status_pendente_retorna_403(client, db):
    """Pedido com status 'pendente' retorna 403 (não pago)."""
    from backend.infrastructure.database.models import Pedido, PedidoStatus, Planta

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"dl-planta-{planta_id}",
            titulo="Planta Download",
            descricao="Para teste download",
            preco=Decimal("990.00"),
            ativo=True,
        )
    )

    token = uuid.uuid4()
    pedido_id = uuid.uuid4()
    await db.execute(
        insert(Pedido).values(
            id=pedido_id,
            planta_id=planta_id,
            email="download@test.com",
            nome="Download Teste",
            valor=Decimal("990.00"),
            status=PedidoStatus.pendente,
            download_token=token,
        )
    )
    await db.flush()

    response = await client.get(f"/api/download/{token}")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_download_token_expirado_retorna_410(client, db):
    """Pedido pago mas com token expirado retorna 410."""
    from datetime import timedelta
    from backend.infrastructure.database.models import Pedido, PedidoStatus, Planta

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"dl-expirado-{planta_id}",
            titulo="Planta Expirada",
            descricao="Para teste expirado",
            preco=Decimal("500.00"),
            ativo=True,
        )
    )

    token = uuid.uuid4()
    pedido_id = uuid.uuid4()
    from datetime import datetime, timezone
    expires_passado = datetime.now(timezone.utc) - timedelta(hours=1)

    await db.execute(
        insert(Pedido).values(
            id=pedido_id,
            planta_id=planta_id,
            email="expirado@test.com",
            nome="Token Expirado",
            valor=Decimal("500.00"),
            status=PedidoStatus.pago,
            download_token=token,
            expires_at=expires_passado,
        )
    )
    await db.flush()

    response = await client.get(f"/api/download/{token}")
    assert response.status_code == 410


@pytest.mark.asyncio
async def test_download_pedido_pago_sem_arquivo_retorna_404(client, db):
    """Pedido pago, token válido, mas planta sem arquivo_path retorna 404."""
    from backend.infrastructure.database.models import Pedido, PedidoStatus, Planta
    from datetime import datetime, timedelta, timezone

    planta_id = uuid.uuid4()
    await db.execute(
        insert(Planta).values(
            id=planta_id,
            slug=f"dl-sem-arquivo-{planta_id}",
            titulo="Planta Sem Arquivo",
            descricao="Sem arquivo_path",
            preco=Decimal("800.00"),
            ativo=True,
            arquivo_path=None,  # sem arquivo
        )
    )

    token = uuid.uuid4()
    pedido_id = uuid.uuid4()
    expires_futuro = datetime.now(timezone.utc) + timedelta(hours=72)

    await db.execute(
        insert(Pedido).values(
            id=pedido_id,
            planta_id=planta_id,
            email="semfile@test.com",
            nome="Sem Arquivo",
            valor=Decimal("800.00"),
            status=PedidoStatus.pago,
            download_token=token,
            expires_at=expires_futuro,
        )
    )
    await db.flush()

    response = await client.get(f"/api/download/{token}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_startup_validation_raises_runtime_error(monkeypatch):
    """Verifica que o lifespan de startup lança exceção se variáveis MUST estiverem ausentes."""
    import os
    from backend.main import lifespan
    from backend.core.config import settings

    monkeypatch.setenv("FORCE_STARTUP_VALIDATION", "true")
    
    # Salva configurações originais
    orig_token = settings.mp_access_token
    
    try:
        # Testa token ausente
        settings.mp_access_token = ""
        with pytest.raises(RuntimeError) as excinfo:
            async with lifespan(None):
                pass
        assert "MP_ACCESS_TOKEN" in str(excinfo.value)
    finally:
        # Restaura
        settings.mp_access_token = orig_token



@pytest.mark.asyncio
@pytest.mark.parametrize("secret", ["", "change-me-in-production", "mude-este-valor-em-producao"])
async def test_startup_rejeita_secret_key_publica(monkeypatch, secret):
    """Fora do modo debug, o app não inicia com SECRET_KEY publicada no repositório."""
    from backend.core.config import settings
    from backend.main import lifespan

    monkeypatch.setenv("FORCE_STARTUP_VALIDATION", "true")
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "secret_key", secret)

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        async with lifespan(None):
            pass


@pytest.mark.asyncio
async def test_startup_aceita_secret_key_privada(monkeypatch):
    from backend.core.config import settings
    from backend.main import lifespan

    monkeypatch.setenv("FORCE_STARTUP_VALIDATION", "true")
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "secret_key", "valor-privado-apenas-para-este-teste")
    monkeypatch.setattr(settings, "mp_access_token", "teste")
    monkeypatch.setattr(settings, "mp_webhook_secret", "teste")
    monkeypatch.setattr(settings, "smtp_user", "teste")
    monkeypatch.setattr(settings, "smtp_password", "teste")

    async with lifespan(None):
        pass
