/* Renders the typed cells of the table data endpoints
 * (application/table_data.py) as DOM nodes and typesets the LaTeX in them.
 * Cell text reaches the page only as text nodes, so nothing in the data can
 * inject markup.
 */
/* A page can load this twice (datatable.scripts() and forms.formscripts()),
 * so the module is only built once */
var bgtables = window.bgtables || (function(){
    "use strict";

    /* Escape `text` for use inside an HTML string (the DataTables display
     * render, which is replaced by real nodes in createdCell) */
    function esc(text){
        return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    /* GET `url` with the query `params` added, parsed as JSON; errors carry
     * the message of the API's error body */
    function fetchJson(url, params){
        const target = new URL(url, window.location.href);
        for(const [key, value] of Object.entries(params || {}))
            if(value !== undefined && value !== null)
                target.searchParams.set(key, value);
        return fetch(target).then(response =>
            response.json().catch(() => ({})).then(data => {
                if(!response.ok)
                    throw new Error((data.error && data.error.message)
                                    || response.statusText);
                return data;
            }));
    }

    function node(tag, className, text){
        const result = document.createElement(tag);
        if(className)
            result.className = className;
        if(text !== undefined)
            result.textContent = text;
        return result;
    }

    // the server only sends these; a second check in case it ever sends more
    function isSafeHref(href){
        return /^(https?:\/\/|\/|#|\?)/i.test(href);
    }

    function partNode(part){
        const linked = part.href && isSafeHref(part.href);
        const result = node(linked ? 'a' : 'span', part.class, part.text);
        if(linked){
            result.href = part.href;
            if(part.external){
                result.target = '_blank';
                result.rel = 'noopener';
            }
        }
        return result;
    }

    function partFragment(part){
        const fragment = document.createDocumentFragment();
        fragment.appendChild(partNode(part));
        if(part.note)
            fragment.appendChild(document.createTextNode(part.note));
        return fragment;
    }

    /* The content of a cell: its parts in their layout, or its text, linked
     * if it has an href, then its badge */
    function cellNode(cell){
        const fragment = document.createDocumentFragment();
        const parts = cell.parts || [];
        if(cell.layout === 'breadcrumb' && parts.length){
            const list = node('ol', 'breadcrumb mb-0 p-0 bg-transparent');
            for(const part of parts){
                const item = node('li', 'breadcrumb-item'
                                  + (part.active ? ' active' : ''));
                item.appendChild(partFragment(part));
                list.appendChild(item);
            }
            fragment.appendChild(list);
        }else if(parts.length){
            parts.forEach((part, i) => {
                if(i && cell.layout === 'lines')
                    fragment.appendChild(document.createElement('br'));
                else if(i)
                    fragment.appendChild(document.createTextNode(
                        cell.layout === 'semicolon' ? '; ' : ' '));
                fragment.appendChild(partFragment(part));
            });
        }else{
            fragment.appendChild(partNode({text: cell.text, href: cell.href}));
        }
        if(cell.note)
            fragment.appendChild(node('small', 'text-secondary ms-1', cell.note));
        if(cell.badge){
            const badge = node('span', 'badge text-bg-secondary ms-1', cell.badge);
            if(cell.badge_title)
                badge.title = cell.badge_title;
            fragment.appendChild(badge);
        }
        return fragment;
    }

    /* The text of a cell as it reads on the page: what the search matches and
     * the CSV export writes (the name, its note and its badge) */
    function cellText(cell){
        return [cell.text, cell.note, cell.badge].filter(Boolean).join(' ');
    }

    function styleCell(td, cell){
        if(cell.class)
            td.className = cell.class;
        if(cell.title)
            td.title = cell.title;
    }

    /* Replace the rows of `tbody` with `rows` (the `data` of a response) */
    function fill(tbody, rows){
        if(window.MathJax && MathJax.typesetClear)
            MathJax.typesetClear([tbody]);
        const fragment = document.createDocumentFragment();
        for(const row of rows){
            const tr = document.createElement('tr');
            if(row.class)
                tr.className = row.class;
            if(row.id)
                tr.dataset.original_id = row.id;
            for(const cell of row.cells){
                const td = document.createElement('td');
                styleCell(td, cell);
                td.appendChild(cellNode(cell));
                tr.appendChild(td);
            }
            fragment.appendChild(tr);
        }
        tbody.replaceChildren(fragment);
    }

    /* Typeset the `\(..\)` in `root` once MathJax is ready. Without MathJax
     * (a page that doesn't load it, or still loading: its own startup
     * typesets the whole page then) this does nothing. Never rejects. */
    let typesetting = Promise.resolve();
    function typeset(root){
        if(!window.MathJax)
            return typesetting;
        typesetting = typesetting
            .then(() => MathJax.startup && MathJax.startup.promise)
            .then(() => MathJax.typesetPromise
                  ? MathJax.typesetPromise([root]) : null)
            .catch(() => {});
        return typesetting;
    }

    const NOTES = 'p.results-table-filtered, p.results-table-error';

    /* Show a `contributions` response in `div`, which holds a table with its
     * headings and an empty tbody */
    function showContributions(div, data){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        if(data.filtered)
            div.prepend(node('p', 'text-secondary small mb-1 results-table-filtered',
                `Only the ${data.count} of ${data.ntotal} source terms `
                + 'passing the budget filters below.'));
        fill(div.querySelector('tbody'), data.data);
        return typeset(div);
    }

    function contributionsError(div, message){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        div.querySelector('tbody').replaceChildren();
        div.prepend(node('p', 'results-table-error text-danger', message));
    }

    return {esc: esc, fetchJson: fetchJson, cellNode: cellNode,
            cellText: cellText, styleCell: styleCell, fill: fill,
            typeset: typeset, showContributions: showContributions,
            contributionsError: contributionsError};
})();
