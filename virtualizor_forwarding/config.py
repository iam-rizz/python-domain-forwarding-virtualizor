"""
Configuration management for Virtualizor Forwarding Tool.

Handles loading, saving, and managing multi-host configurations.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import List, Optional

from .models import Config, HostProfile

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    """Configuration related errors."""

    pass


class ConfigManager:
    """Manages application configuration with multiple host profiles."""

    DEFAULT_CONFIG_DIR = "~/.config/virtualizor-forwarding"
    CONFIG_FILENAME = "config.json"

    def __init__(self, config_path: Optional[str] = None) -> None:
        """
        Initialize ConfigManager.

        Args:
            config_path: Optional custom path to config file.
                        Defaults to ~/.config/virtualizor-forwarding/config.json
        """
        if config_path:
            self._config_path = Path(config_path).expanduser()
        else:
            self._config_path = (
                Path(self.DEFAULT_CONFIG_DIR).expanduser() / self.CONFIG_FILENAME
            )

        self._config: Optional[Config] = None

    @property
    def config_path(self) -> Path:
        """Get the configuration file path."""
        return self._config_path

    def _ensure_config_dir(self) -> None:
        """Ensure configuration directory exists."""
        self._config_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    @staticmethod
    def _open_private(path: str, flags: int) -> int:
        """Create files that only the owner can read (opener for open())."""
        return os.open(path, flags, 0o600)

    def _restrict_permissions(self) -> None:
        """Fix the mode of a config file created by an older version."""
        try:
            if self._config_path.stat().st_mode & 0o077:
                os.chmod(self._config_path, 0o600)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning(
                "Other users may be able to read the API credentials in %s: %s",
                self._config_path,
                e,
            )

    def load(self) -> Config:
        """
        Load configuration from file.

        Returns:
            Config object with loaded data or empty config if file doesn't exist.

        Raises:
            ConfigError: If config file is corrupted or unreadable.
        """
        if not self._config_path.exists():
            self._config = Config()
            return self._config

        self._restrict_permissions()

        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._config = Config.from_dict(data)
            return self._config
        except json.JSONDecodeError as e:
            raise ConfigError(
                f"Configuration file is corrupted: {e}\n"
                f"File: {self._config_path}\n"
                "Try removing the file or restoring from backup."
            )
        except Exception as e:
            raise ConfigError(f"Failed to load configuration: {e}")

    def save(self, config: Optional[Config] = None) -> None:
        """
        Save configuration to file.

        Args:
            config: Config object to save. Uses internal config if not provided.

        Raises:
            ConfigError: If save operation fails.
        """
        if config is not None:
            self._config = config

        if self._config is None:
            self._config = Config()

        try:
            # Serialize first: an error here must not leave a truncated file
            content = json.dumps(self._config.to_dict(), indent=2)
            self._ensure_config_dir()
            self._restrict_permissions()
            with open(
                self._config_path, "w", encoding="utf-8", opener=self._open_private
            ) as f:
                f.write(content)
        except Exception as e:
            raise ConfigError(f"Failed to save configuration: {e}")

    def add_host(self, name: str, profile: HostProfile) -> None:
        """
        Add new host profile.

        Args:
            name: Unique name for the host profile.
            profile: HostProfile object to add.

        Raises:
            ConfigError: If host with same name already exists.
        """
        if self._config is None:
            self.load()

        if name in self._config.hosts:
            raise ConfigError(f"Host profile '{name}' already exists.")

        self._config.hosts[name] = profile

        # Set as default if it's the first host
        if len(self._config.hosts) == 1:
            self._config.default_host = name

        self.save()

    def remove_host(self, name: str) -> None:
        """
        Remove host profile.

        Args:
            name: Name of the host profile to remove.

        Raises:
            ConfigError: If host doesn't exist.
        """
        if self._config is None:
            self.load()

        if name not in self._config.hosts:
            raise ConfigError(f"Host profile '{name}' does not exist.")

        del self._config.hosts[name]

        # Update default if removed host was default
        if self._config.default_host == name:
            if self._config.hosts:
                self._config.default_host = next(iter(self._config.hosts.keys()))
            else:
                self._config.default_host = None

        self.save()

    def get_host(self, name: str) -> HostProfile:
        """
        Get specific host profile.

        Args:
            name: Name of the host profile.

        Returns:
            HostProfile object.

        Raises:
            ConfigError: If host doesn't exist.
        """
        if self._config is None:
            self.load()

        if name not in self._config.hosts:
            raise ConfigError(
                f"Host profile '{name}' does not exist.\n"
                f"Available hosts: {', '.join(self._config.hosts.keys()) or 'none'}"
            )

        return self._config.hosts[name]

    def list_hosts(self) -> List[str]:
        """
        List all configured host names.

        Returns:
            List of host profile names.
        """
        if self._config is None:
            self.load()

        return list(self._config.hosts.keys())

    def set_default(self, name: str) -> None:
        """
        Set default host profile.

        Args:
            name: Name of the host profile to set as default.

        Raises:
            ConfigError: If host doesn't exist.
        """
        if self._config is None:
            self.load()

        if name not in self._config.hosts:
            raise ConfigError(f"Host profile '{name}' does not exist.")

        self._config.default_host = name
        self.save()

    def set_tls(
        self, name: str, verify_tls: bool, ca_cert: Optional[str] = None
    ) -> None:
        """
        Change how the certificate of a host is checked.

        Args:
            name: Name of the host profile.
            verify_tls: Whether to check the certificate.
            ca_cert: Path to a CA certificate file, or None for the public CAs.

        Raises:
            ConfigError: If host doesn't exist.
        """
        profile = self.get_host(name)
        profile.verify_tls = verify_tls
        profile.ca_cert = ca_cert
        self.save()

    def get_default(self) -> Optional[HostProfile]:
        """
        Get default host profile.

        Returns:
            Default HostProfile or None if not set.
        """
        if self._config is None:
            self.load()

        if not self._config.default_host:
            return None

        return self._config.hosts.get(self._config.default_host)

    def get_default_name(self) -> Optional[str]:
        """
        Get name of default host profile.

        Returns:
            Name of default host or None if not set.
        """
        if self._config is None:
            self.load()

        return self._config.default_host

    def has_hosts(self) -> bool:
        """Check if any hosts are configured."""
        if self._config is None:
            self.load()

        return len(self._config.hosts) > 0

    def get_all_hosts(self) -> dict[str, HostProfile]:
        """Get all host profiles."""
        if self._config is None:
            self.load()

        return self._config.hosts.copy()
