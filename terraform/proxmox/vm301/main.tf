terraform {
  required_version = ">= 1.5.0, < 2.0.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.66.1"
    }
  }
}

provider "proxmox" {
  endpoint = "https://10.0.10.4:8006/"
  insecure = false
}

data "proxmox_virtual_environment_vms" "existing" {
  node_name = "storage"
  filter {
    name   = "name"
    values = ["macOS-VM"]
  }
}

import {
  to = proxmox_virtual_environment_vm.test_desktop
  id = "storage/301"
}

resource "proxmox_virtual_environment_vm" "test_desktop" {
  node_name     = "storage"
  vm_id         = 301
  name          = "macOS-VM"
  tags          = ["apple", "guiVM", "macos", "tahoe"]
  bios          = "ovmf"
  machine       = "q35"
  on_boot       = false
  started       = false
  reboot        = false
  tablet_device = false
  scsi_hardware = "virtio-scsi-pci"

  cpu {
    cores   = 4
    sockets = 1
    type    = "kvm64"
  }

  memory {
    dedicated = 8192
    floating  = 0
  }

  operating_system {
    type = "l26"
  }

  agent {
    enabled = true
  }

  network_device {
    model       = "virtio"
    bridge      = "vmbr0"
    mac_address = "BC:24:11:35:33:CC"
    firewall    = true
  }

  vga {
    type   = "vmware"
    memory = 256
  }

  efi_disk {
    datastore_id      = "local-lvm"
    type              = "4m"
    pre_enrolled_keys = true
  }

  lifecycle {
    prevent_destroy = true
    precondition {
      condition = length([
        for vm in data.proxmox_virtual_environment_vms.existing.vms : vm
        if vm.vm_id == 301 && vm.node_name == "storage" && !vm.template
      ]) == 1
      error_message = "Expected existing QEMU VM storage/301 (macOS-VM). This adoption root must not create a replacement."
    }

    ignore_changes = [
      # The operator owns the console, media, boot order, power and machine identity.
      started, cdrom, boot_order, kvm_arguments, smbios,
      # Unset on this existing guest; don't replace implicit native defaults at import.
      on_boot, keyboard_layout, agent[0].type,
      # Provider-operation settings have no corresponding Proxmox configuration fields.
      migrate, reboot, stop_on_destroy, timeout_clone, timeout_create, timeout_migrate,
      timeout_move_disk, timeout_reboot, timeout_shutdown_vm, timeout_start_vm, timeout_stop_vm,
    ]

    # 0.66.1 reads the two IDE media slots into disk[], including an ISO with
    # size=0. Don't replay this lossy list as a disk creation specification.
    postcondition {
      condition = length([
        for d in self.disk : d if d.interface == "virtio0" && d.datastore_id == "local-lvm" &&
        d.path_in_datastore == "vm-301-disk-1" && d.size == 50
      ]) == 1
      error_message = "The existing 50 GiB virtio0 volume no longer matches. Stop and inspect; do not create or resize a disk."
    }
  }
}
