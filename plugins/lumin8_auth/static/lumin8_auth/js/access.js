// Access pages: directory typeahead, bulk-invite batches, copy button.
// No dependencies; one ES module.

function debounce (fn, ms) {
    let timer
    return (...args) => {
        clearTimeout(timer)
        timer = setTimeout(() => fn(...args), ms)
    }
}

function setupTypeahead (input) {
    const url = input.dataset.lumin8DirectorySearch
    const listbox = document.createElement('ul')
    listbox.id = 'lumin8-directory-results'
    listbox.setAttribute('role', 'listbox')
    listbox.className = 'list-group'
    listbox.hidden = true
    input.after(listbox)
    input.setAttribute('role', 'combobox')
    input.setAttribute('aria-autocomplete', 'list')
    input.setAttribute('aria-expanded', 'false')
    input.setAttribute('aria-controls', listbox.id)

    let controller = null
    let active = -1

    const options = () => [...listbox.querySelectorAll('[role="option"]:not([aria-disabled="true"])')]
    const close = () => {
        listbox.hidden = true
        input.setAttribute('aria-expanded', 'false')
        input.removeAttribute('aria-activedescendant')
        active = -1
    }
    const message = (text) => {
        listbox.replaceChildren()
        const item = document.createElement('li')
        item.className = 'list-group-item'
        item.textContent = text
        listbox.append(item)
        listbox.hidden = false
        input.setAttribute('aria-expanded', 'true')
    }
    const choose = (option) => {
        input.value = option.dataset.email
        const name = document.getElementById('id_display_name')
        if (name && !name.value) name.value = option.dataset.name
        close()
    }
    const highlight = (index) => {
        const items = options()
        items.forEach((el) => el.setAttribute('aria-selected', 'false'))
        if (!items.length) return
        active = (index + items.length) % items.length
        items[active].setAttribute('aria-selected', 'true')
        input.setAttribute('aria-activedescendant', items[active].id)
    }
    const render = (data) => {
        if (!data.available) return message('Directory search unavailable — type a full email address')
        if (!data.results.length) return message('No matches — type a full email address')
        listbox.replaceChildren()
        data.results.forEach((person, index) => {
            const item = document.createElement('li')
            item.id = `lumin8-directory-option-${index}`
            item.setAttribute('role', 'option')
            item.setAttribute('aria-selected', 'false')
            item.className = 'list-group-item'
            item.dataset.email = person.email
            item.dataset.name = person.name
            const unavailable = person.state !== 'none'
            if (unavailable) item.setAttribute('aria-disabled', 'true')
            item.textContent = `${person.name} <${person.email}>${person.guest ? ' (guest)' : ''}${unavailable ? ` — ${person.state}` : ''}`
            if (!unavailable) item.addEventListener('mousedown', (event) => { event.preventDefault(); choose(item) })
            listbox.append(item)
        })
        listbox.hidden = false
        input.setAttribute('aria-expanded', 'true')
    }

    const search = debounce(async () => {
        const q = input.value.trim()
        if (q.length < 3) return close()
        if (controller) controller.abort()
        controller = new AbortController()
        listbox.setAttribute('aria-busy', 'true')
        message('Searching…')
        try {
            const response = await fetch(`${url}?q=${encodeURIComponent(q)}`, { signal: controller.signal, credentials: 'same-origin' })
            if (!response.ok) throw new Error(String(response.status))
            render(await response.json())
        } catch (error) {
            if (error.name === 'AbortError') return
            render({ available: false, results: [] })
        } finally {
            listbox.setAttribute('aria-busy', 'false')
        }
    }, 250)

    input.addEventListener('input', search)
    input.addEventListener('keydown', (event) => {
        if (event.key === 'ArrowDown') { event.preventDefault(); highlight(active + 1) } else if (event.key === 'ArrowUp') { event.preventDefault(); highlight(active - 1) } else if (event.key === 'Enter' && active >= 0 && !listbox.hidden) { event.preventDefault(); choose(options()[active]) } else if (event.key === 'Escape') close()
    })
    input.addEventListener('blur', close)
}

function setupBulk (form) {
    const bar = form.querySelector('[data-lumin8-progress]')
    const summary = form.querySelector('[data-lumin8-summary]')
    const size = Number(form.dataset.batchSize) || 20

    form.addEventListener('submit', async (event) => {
        event.preventDefault()
        const ids = [...form.querySelectorAll('input[name="user_ids"]:checked')].map((box) => Number(box.value))
        if (!ids.length) return
        const token = form.querySelector('input[name="csrfmiddlewaretoken"]').value
        const totals = { sent: 0, skipped: [], failed: [] }
        const button = form.querySelector('button[type="submit"]')
        button.disabled = true
        const started = performance.now()
        for (let offset = 0; offset < ids.length; offset += size) {
            const chunk = ids.slice(offset, offset + size)
            try {
                const response = await fetch(form.dataset.url, {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
                    body: JSON.stringify({ user_ids: chunk, groups_mode: 'keep' })
                })
                if (!response.ok) throw new Error(String(response.status))
                const data = await response.json()
                totals.sent += data.sent.length
                totals.skipped.push(...data.skipped)
                totals.failed.push(...data.failed)
            } catch (error) {
                chunk.forEach((id) => totals.failed.push({ id, reason: 'request failed' }))
            }
            const done = Math.min(offset + size, ids.length)
            const percent = Math.round((done / ids.length) * 100)
            bar.style.width = `${percent}%`
            bar.setAttribute('aria-valuenow', String(percent))
        }
        const seconds = ((performance.now() - started) / 1000).toFixed(1)
        const reasons = [...totals.skipped, ...totals.failed].map((item) => `#${item.id}: ${item.reason}`).join('; ')
        summary.textContent = `sent=${totals.sent} skipped=${totals.skipped.length} failed=${totals.failed.length} in ${seconds}s${reasons ? ` — ${reasons}` : ''}`
        button.disabled = false
    })
}

function setupCopy (button) {
    button.addEventListener('click', async () => {
        const field = document.getElementById(button.dataset.lumin8Copy)
        field.select()
        try {
            await navigator.clipboard.writeText(field.value)
            button.textContent = 'Copied'
        } catch (error) {
            document.execCommand('copy')
        }
    })
}

document.querySelectorAll('input[data-lumin8-directory-search]').forEach(setupTypeahead)
document.querySelectorAll('form[data-lumin8-bulk]').forEach(setupBulk)
document.querySelectorAll('[data-lumin8-copy]').forEach(setupCopy)
