"""Tenant, user, and membership repository interfaces and implementations."""

from abc import abstractmethod
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from uuid import UUID, uuid4
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.tenant import Tenant, TenantMembership, User
from backend.app.repositories.base import DuplicateEntityException, IRepository


class ITenantRepository(IRepository[Tenant]):
    """Abstract interface for tenant, user, and membership management."""

    @abstractmethod
    async def get_by_id(self, tenant_id: UUID) -> Optional[Tenant]:
        """Fetches a tenant by ID."""
        pass

    @abstractmethod
    async def get_by_slug(self, slug: str) -> Optional[Tenant]:
        """Fetches a tenant by URL slug."""
        pass

    @abstractmethod
    async def create_tenant(self, slug: str, name: str, tier: str = "standard") -> Tenant:
        """Creates a new tenant boundary."""
        pass

    @abstractmethod
    async def update_tenant(
        self,
        tenant_id: UUID,
        name: Optional[str] = None,
        tier: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Tenant]:
        """Updates mutable tenant fields."""
        pass

    @abstractmethod
    async def list_tenants_for_user(
        self, user_id: UUID
    ) -> List[Tuple[Tenant, TenantMembership]]:
        """Lists active tenants and memberships for a user."""
        pass

    @abstractmethod
    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        """Fetches a user by ID."""
        pass

    @abstractmethod
    async def get_user_by_email(self, email: str) -> Optional[User]:
        """Fetches a user by normalized email."""
        pass

    @abstractmethod
    async def create_user(
        self,
        email: str,
        hashed_password: str,
        full_name: Optional[str] = None,
    ) -> User:
        """Creates a new user account."""
        pass

    @abstractmethod
    async def get_membership(self, tenant_id: UUID, user_id: UUID) -> Optional[TenantMembership]:
        """Fetches a user's membership and role in a tenant."""
        pass

    @abstractmethod
    async def add_membership(
        self, tenant_id: UUID, user_id: UUID, role: str = "Viewer"
    ) -> TenantMembership:
        """Associates a user with a tenant."""
        pass

    @abstractmethod
    async def update_membership_role(
        self, tenant_id: UUID, user_id: UUID, role: str
    ) -> Optional[TenantMembership]:
        """Updates an existing membership role."""
        pass


class PostgresTenantRepository(ITenantRepository):
    """SQLAlchemy 2.0 PostgreSQL implementation."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, tenant_id: UUID) -> Optional[Tenant]:
        stmt = select(Tenant).where(Tenant.id == tenant_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Optional[Tenant]:
        stmt = select(Tenant).where(Tenant.slug == slug)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_tenant(self, slug: str, name: str, tier: str = "standard") -> Tenant:
        existing = await self.get_by_slug(slug)
        if existing:
            raise DuplicateEntityException(f"Tenant with slug '{slug}' already exists.")

        tenant = Tenant(slug=slug, name=name, tier=tier)
        try:
            async with self.session.begin_nested():
                self.session.add(tenant)
                await self.session.flush()
            return tenant
        except IntegrityError as exc:
            raise DuplicateEntityException(f"Tenant with slug '{slug}' already exists.") from exc

    async def update_tenant(
        self,
        tenant_id: UUID,
        name: Optional[str] = None,
        tier: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Tenant]:
        tenant = await self.get_by_id(tenant_id)
        if not tenant:
            return None
        if name is not None:
            tenant.name = name
        if tier is not None:
            tenant.tier = tier
        if is_active is not None:
            tenant.is_active = is_active
        tenant.updated_at = datetime.now(timezone.utc)
        await self.session.flush()
        return tenant

    async def list_tenants_for_user(
        self, user_id: UUID
    ) -> List[Tuple[Tenant, TenantMembership]]:
        stmt = (
            select(Tenant, TenantMembership)
            .join(TenantMembership, TenantMembership.tenant_id == Tenant.id)
            .where(
                TenantMembership.user_id == user_id,
                TenantMembership.status == "active",
                Tenant.is_active.is_(True),
            )
            .order_by(Tenant.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.all())

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        stmt = select(User).where(User.id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> Optional[User]:
        normalized = email.strip().lower()
        stmt = select(User).where(User.email == normalized)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user(
        self,
        email: str,
        hashed_password: str,
        full_name: Optional[str] = None,
    ) -> User:
        normalized = email.strip().lower()
        existing = await self.get_user_by_email(normalized)
        if existing:
            raise DuplicateEntityException(f"User with email '{normalized}' already exists.")
        user = User(
            email=normalized,
            hashed_password=hashed_password,
            full_name=full_name,
            is_active=True,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(user)
                await self.session.flush()
            return user
        except IntegrityError as exc:
            raise DuplicateEntityException(
                f"User with email '{normalized}' already exists."
            ) from exc

    async def get_membership(self, tenant_id: UUID, user_id: UUID) -> Optional[TenantMembership]:
        stmt = select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def add_membership(
        self, tenant_id: UUID, user_id: UUID, role: str = "Viewer"
    ) -> TenantMembership:
        existing = await self.get_membership(tenant_id, user_id)
        if existing:
            return existing

        membership = TenantMembership(tenant_id=tenant_id, user_id=user_id, role=role)
        self.session.add(membership)
        await self.session.flush()
        return membership

    async def update_membership_role(
        self, tenant_id: UUID, user_id: UUID, role: str
    ) -> Optional[TenantMembership]:
        membership = await self.get_membership(tenant_id, user_id)
        if not membership:
            return None
        membership.role = role
        membership.updated_at = datetime.now(timezone.utc)
        await self.session.flush()
        return membership


class InMemoryTenantRepository(ITenantRepository):
    """Explicit in-memory adapter for unit testing and offline development."""

    def __init__(self):
        self._tenants: Dict[UUID, Tenant] = {}
        self._slug_index: Dict[str, UUID] = {}
        self._users: Dict[UUID, User] = {}
        self._email_index: Dict[str, UUID] = {}
        self._memberships: Dict[Tuple[UUID, UUID], TenantMembership] = {}

    async def get_by_id(self, tenant_id: UUID) -> Optional[Tenant]:
        return self._tenants.get(tenant_id)

    async def get_by_slug(self, slug: str) -> Optional[Tenant]:
        tid = self._slug_index.get(slug)
        return self._tenants.get(tid) if tid else None

    async def create_tenant(self, slug: str, name: str, tier: str = "standard", is_active: bool = True) -> Tenant:
        if slug in self._slug_index:
            raise DuplicateEntityException(f"Tenant with slug '{slug}' already exists.")
        now = datetime.now(timezone.utc)
        tenant = Tenant(
            id=uuid4(),
            slug=slug,
            name=name,
            tier=tier,
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )
        self._tenants[tenant.id] = tenant
        self._slug_index[slug] = tenant.id
        return tenant

    async def update_tenant(
        self,
        tenant_id: UUID,
        name: Optional[str] = None,
        tier: Optional[str] = None,
        is_active: Optional[bool] = None,
    ) -> Optional[Tenant]:
        tenant = self._tenants.get(tenant_id)
        if not tenant:
            return None
        if name is not None:
            tenant.name = name
        if tier is not None:
            tenant.tier = tier
        if is_active is not None:
            tenant.is_active = is_active
        tenant.updated_at = datetime.now(timezone.utc)
        return tenant

    async def list_tenants_for_user(
        self, user_id: UUID
    ) -> List[Tuple[Tenant, TenantMembership]]:
        results: List[Tuple[Tenant, TenantMembership]] = []
        for (tid, uid), membership in self._memberships.items():
            if uid == user_id and membership.status == "active":
                tenant = self._tenants.get(tid)
                if tenant and tenant.is_active:
                    results.append((tenant, membership))
        return results

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        return self._users.get(user_id)

    async def get_user_by_email(self, email: str) -> Optional[User]:
        uid = self._email_index.get(email.strip().lower())
        return self._users.get(uid) if uid else None

    async def add_user(self, user: User) -> User:
        self._users[user.id] = user
        if user.email:
            self._email_index[user.email.strip().lower()] = user.id
        return user

    async def create_user(
        self,
        email: str,
        hashed_password: str,
        full_name: Optional[str] = None,
    ) -> User:
        normalized = email.strip().lower()
        if normalized in self._email_index:
            raise DuplicateEntityException(f"User with email '{normalized}' already exists.")
        now = datetime.now(timezone.utc)
        user = User(
            id=uuid4(),
            email=normalized,
            hashed_password=hashed_password,
            full_name=full_name,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        return await self.add_user(user)

    async def get_membership(self, tenant_id: UUID, user_id: UUID) -> Optional[TenantMembership]:
        return self._memberships.get((tenant_id, user_id))

    async def add_membership(
        self, tenant_id: UUID, user_id: UUID, role: str = "Viewer", status: str = "active"
    ) -> TenantMembership:
        key = (tenant_id, user_id)
        if key in self._memberships:
            return self._memberships[key]
        now = datetime.now(timezone.utc)
        membership = TenantMembership(
            id=uuid4(),
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
            status=status,
            created_at=now,
            updated_at=now,
        )
        self._memberships[key] = membership
        return membership

    async def update_membership_role(
        self, tenant_id: UUID, user_id: UUID, role: str
    ) -> Optional[TenantMembership]:
        membership = self._memberships.get((tenant_id, user_id))
        if not membership:
            return None
        membership.role = role
        membership.updated_at = datetime.now(timezone.utc)
        return membership
