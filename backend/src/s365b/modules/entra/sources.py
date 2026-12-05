"""What the Entra module reads from Microsoft Graph.

Each :class:`Category` becomes one protected object (so a job can select,
say, only Conditional Access, and a missing licence for one category does
not fail the others). A category reads one or more :class:`Source` s.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Item = dict[str, Any]

USER_FIELDS = (
    "id,userPrincipalName,displayName,givenName,surname,mail,mailNickname,accountEnabled,"
    "userType,jobTitle,department,companyName,officeLocation,employeeId,employeeType,"
    "employeeHireDate,businessPhones,mobilePhone,faxNumber,streetAddress,city,state,postalCode,"
    "country,usageLocation,preferredLanguage,proxyAddresses,otherMails,imAddresses,"
    "assignedLicenses,ageGroup,consentProvidedForMinor,creationType,createdDateTime,"
    "externalUserState,identities,passwordPolicies,onPremisesSyncEnabled,onPremisesImmutableId,"
    "onPremisesSamAccountName,onPremisesDomainName,onPremisesExtensionAttributes"
)
GROUP_FIELDS = (
    "id,displayName,description,mail,mailEnabled,mailNickname,securityEnabled,groupTypes,"
    "visibility,membershipRule,membershipRuleProcessingState,isAssignableToRole,"
    "assignedLicenses,classification,createdDateTime,expirationDateTime,onPremisesSyncEnabled,"
    "proxyAddresses,resourceProvisioningOptions,preferredDataLocation,theme"
)


@dataclass(frozen=True, slots=True)
class Link:
    """A related list stored inside each item, e.g. a group's members.

    Attributes:
        field: Key the list is stored under (prefixed with ``_`` so it
            cannot clash with Graph properties).
        url: URL template; ``{id}`` is the item's ID.
        when: Only fetch for items where this returns True.
    """

    field: str
    url: str
    when: Callable[[Item], bool] = lambda _: True


@dataclass(frozen=True, slots=True)
class Source:
    """One Graph collection (or single object) read by a category.

    Attributes:
        key: Unique source ID; the item key of singletons.
        item_type: Item type of what it yields.
        label: Shown as the item's folder in the browse view.
        url: Graph URL.
        params: Query parameters.
        singleton: The URL returns one object, not a collection.
        links: Related lists fetched for each item.
        keep: Only store items where this returns True (all items are still
            used for names, e.g. built-in role definitions).
        meta: Item fields copied to the searchable metadata.
    """

    key: str
    item_type: str
    label: str
    url: str
    params: dict[str, str] | None = None
    singleton: bool = False
    links: tuple[Link, ...] = ()
    keep: Callable[[Item], bool] = lambda _: True
    meta: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Category:
    """A protected object of the Entra module.

    Attributes:
        id: Category ID (the protected object's external ID).
        label: Display name.
        description: One line for the UI.
        sources: What it reads, in order.
    """

    id: str
    label: str
    description: str
    sources: tuple[Source, ...] = field(default=())


def _ids(url: str) -> str:
    return url + "?$select=id"


CATEGORIES: tuple[Category, ...] = (
    Category(
        "users",
        "Users",
        "User accounts, profile and licence assignments, manager.",
        (
            Source(
                "users",
                "user",
                "Users",
                "/users",
                {"$select": USER_FIELDS, "$expand": "manager($select=id)"},
                meta=("userPrincipalName", "mail", "accountEnabled", "userType"),
            ),
        ),
    ),
    Category(
        "groups",
        "Groups",
        "Security and Microsoft 365 groups with members and owners.",
        (
            Source(
                "groups",
                "group",
                "Groups",
                "/groups",
                {"$select": GROUP_FIELDS},
                links=(
                    Link("_members", _ids("/groups/{id}/members")),
                    Link("_owners", _ids("/groups/{id}/owners")),
                ),
                meta=("mail", "groupTypes", "securityEnabled", "mailEnabled"),
            ),
        ),
    ),
    Category(
        "administrative_units",
        "Administrative units",
        "Administrative units and their members.",
        (
            Source(
                "administrative_units",
                "administrative_unit",
                "Administrative units",
                "/directory/administrativeUnits",
                links=(Link("_members", _ids("/directory/administrativeUnits/{id}/members")),),
            ),
        ),
    ),
    Category(
        "applications",
        "App registrations",
        "App registrations: permissions, redirect URIs, credential metadata, owners.",
        (
            Source(
                "applications",
                "application",
                "App registrations",
                "/applications",
                links=(Link("_owners", _ids("/applications/{id}/owners")),),
                meta=("appId", "signInAudience"),
            ),
        ),
    ),
    Category(
        "enterprise_apps",
        "Enterprise apps and consents",
        "Service principals, who is assigned to them, and granted permissions.",
        (
            Source(
                "service_principals",
                "service_principal",
                "Enterprise apps",
                "/servicePrincipals",
                links=(
                    Link(
                        "_appRoleAssignedTo",
                        "/servicePrincipals/{id}/appRoleAssignedTo",
                        when=lambda sp: bool(sp.get("appRoles")),
                    ),
                ),
                meta=("appId", "servicePrincipalType", "accountEnabled"),
            ),
            Source(
                "oauth2_grants",
                "oauth2_grant",
                "Delegated permission grants",
                "/oauth2PermissionGrants",
                meta=("clientId", "consentType", "scope"),
            ),
        ),
    ),
    Category(
        "roles",
        "Directory roles",
        "Role assignments, PIM eligibility and custom role definitions.",
        (
            Source(
                "role_definitions",
                "role_definition",
                "Custom role definitions",
                "/roleManagement/directory/roleDefinitions",
                keep=lambda d: not d.get("isBuiltIn", True),
            ),
            Source(
                "role_assignments",
                "role_assignment",
                "Role assignments",
                "/roleManagement/directory/roleAssignments",
                {"$expand": "principal"},
                meta=("roleDefinitionId", "principalId", "directoryScopeId"),
            ),
            Source(
                "role_eligibility",
                "role_eligibility",
                "Eligible role assignments (PIM)",
                "/roleManagement/directory/roleEligibilitySchedules",
                {"$expand": "principal"},
                meta=("roleDefinitionId", "principalId", "directoryScopeId"),
            ),
        ),
    ),
    Category(
        "conditional_access",
        "Conditional Access",
        "Conditional Access policies, named locations, authentication strengths.",
        (
            Source(
                "ca_policies",
                "ca_policy",
                "Policies",
                "/identity/conditionalAccess/policies",
                meta=("state",),
            ),
            Source(
                "named_locations",
                "named_location",
                "Named locations",
                "/identity/conditionalAccess/namedLocations",
            ),
            Source(
                "authentication_strengths",
                "authentication_strength",
                "Authentication strengths",
                "/policies/authenticationStrengthPolicies",
                keep=lambda p: p.get("policyType") != "builtIn",
            ),
        ),
    ),
    Category(
        "policies",
        "Tenant policies",
        "Authorization, authentication methods, security defaults, consent, cross-tenant.",
        (
            Source(
                "authorization_policy",
                "policy",
                "Policies",
                "/policies/authorizationPolicy",
                singleton=True,
            ),
            Source(
                "authentication_methods_policy",
                "policy",
                "Policies",
                "/policies/authenticationMethodsPolicy",
                singleton=True,
            ),
            Source(
                "security_defaults",
                "policy",
                "Policies",
                "/policies/identitySecurityDefaultsEnforcementPolicy",
                singleton=True,
            ),
            Source(
                "admin_consent_request_policy",
                "policy",
                "Policies",
                "/policies/adminConsentRequestPolicy",
                singleton=True,
            ),
            Source(
                "cross_tenant_default",
                "policy",
                "Policies",
                "/policies/crossTenantAccessPolicy/default",
                singleton=True,
            ),
            Source(
                "cross_tenant_partners",
                "cross_tenant_partner",
                "Cross-tenant partners",
                "/policies/crossTenantAccessPolicy/partners",
            ),
        ),
    ),
    Category(
        "organization",
        "Organization and domains",
        "Company information, technical contacts and domains.",
        (
            Source("organization", "organization", "Organization", "/organization"),
            Source(
                "domains",
                "domain",
                "Domains",
                "/domains",
                meta=("isVerified", "isDefault", "authenticationType"),
            ),
        ),
    ),
)

BY_ID = {c.id: c for c in CATEGORIES}
