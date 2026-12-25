// What a module from the person's folder is handed. People write against these names, so none of them goes away or
// changes its meaning. docs/modules.md tells about them.
import * as React from 'react'
import { call, sentence } from '../../api/client'
import { changed, useData } from '../../api/data'
import { current } from '../../chat/open'
import { closePanel, openPanel } from '../../core/layout'
import { Link, navigate } from '../../core/router'
import { useUi } from '../../core/settings'
import { createKept, createStore, useStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Button, IconButton } from '../../ui/button'
import { CopyButton, copyText } from '../../ui/copy'
import { askFor, confirm, Dialog } from '../../ui/dialog'
import { KeptField, Segments, SelectField, Switch, TextField } from '../../ui/fields'
import { Icon } from '../../ui/icon'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'

export const podium = {
  React,
  h: React.createElement,
  ui: {
    Button,
    CopyButton,
    Dialog,
    Icon,
    IconButton,
    KeptField,
    Link,
    MenuButton,
    Nothing,
    Page,
    Problem,
    Row,
    Rows,
    Section,
    Segments,
    SelectField,
    Switch,
    TextField,
  },
  toast,
  confirm,
  askFor,
  copyText,
  navigate,
  openPanel,
  closePanel,
  /** The chat on the page, or null. */
  chat: () => current.get(),
  call,
  useData,
  changed,
  sentence,
  createStore,
  createKept,
  useStore,
  useUi,
}
